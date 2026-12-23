// V1 browser smoke test. Run after npm run build.
import { spawn } from 'node:child_process'
import { rm } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import assert from 'node:assert/strict'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const browser = process.env.CHROME_PATH || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'
if (!existsSync(browser)) throw Error('Set CHROME_PATH to the installed Chromium browser.')

const token = Date.now()
const profile = path.join(root, 'backend', 'data', 'v1-browser-test-' + token)
const database = path.join(root, 'backend', 'data', 'v1-browser-test-' + token + '.db')
const port = 18921
const debugPort = 18922
const base = 'http://127.0.0.1:' + port
const backend = spawn(process.env.PYTHON || 'python', ['backend/server.py'], {
  cwd: root,
  windowsHide: true,
  env: { ...process.env, ESP_URL: 'disabled', RAILWAY_PORT: String(port), RAILWAY_DB: database },
  stdio: 'ignore',
})

let chrome
let socket
let browserLog = ''
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))

async function stopProcess(child) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return
  const exited = new Promise(resolve => child.once('exit', resolve))
  child.kill()
  await Promise.race([exited, sleep(5000)])
}

async function waitFor(fn, label, timeout = 10000) {
  const start = Date.now()
  while (Date.now() - start < timeout) {
    try {
      const result = await fn()
      if (result) return result
    } catch {}
    await sleep(150)
  }
  throw Error('Timed out: ' + label)
}

try {
  await waitFor(async () => (await fetch(base + '/api/current')).ok, 'V1 backend')
  chrome = spawn(browser, [
    '--headless=new', '--disable-gpu', '--disable-background-networking', '--no-first-run',
    '--no-default-browser-check', '--remote-debugging-address=127.0.0.1',
    '--remote-debugging-port=' + debugPort, '--user-data-dir=' + profile,
    '--window-size=1440,1000', 'about:blank',
  ], { windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'] })
  chrome.stderr.on('data', chunk => { browserLog = (browserLog + chunk.toString()).slice(-3000) })

  const tab = await waitFor(async () =>
    (await (await fetch('http://127.0.0.1:' + debugPort + '/json/list')).json())
      .find(item => item.type === 'page'),
  'Chromium debugging endpoint')
  socket = new WebSocket(tab.webSocketDebuggerUrl)
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, { once: true })
    socket.addEventListener('error', reject, { once: true })
  })

  let nextId = 0
  const pending = new Map()
  const errors = []
  socket.addEventListener('message', event => {
    const message = JSON.parse(event.data)
    if (message.id) {
      pending.get(message.id)?.(message)
      pending.delete(message.id)
    }
    if (message.method === 'Runtime.exceptionThrown') {
      errors.push(message.params.exceptionDetails.text)
    }
  })

  function cdp(method, params = {}) {
    return new Promise((resolve, reject) => {
      const id = ++nextId
      pending.set(id, message => message.error
        ? reject(Error(message.error.message))
        : resolve(message.result))
      socket.send(JSON.stringify({ id, method, params }))
    })
  }

  async function evaluate(expression) {
    const result = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })
    if (result.exceptionDetails) throw Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text)
    return result.result.value
  }

  const check = (expression, label) => waitFor(() => evaluate(expression), label)
  const click = label => evaluate(
    '(()=>{const b=[...document.querySelectorAll("button")].find(x=>x.textContent.trim()==='
      + JSON.stringify(label) + ');if(!b)return false;b.click();return true})()',
  )

  await cdp('Runtime.enable')
  await cdp('Page.enable')
  await cdp('Page.navigate', { url: base })
  await check("document.title==='Railway Monitor' && Boolean(document.querySelector('.technical-main'))", 'V1 technical page')
  await check("document.body.innerText.includes('Thiết bị offline')", 'offline state without ESP')
  await check("document.querySelector('link[rel=manifest]')?.getAttribute('href')==='/manifest.webmanifest'", 'V1 PWA manifest')
  await check("navigator.serviceWorker?.getRegistrations().then(r=>r.length>0)", 'V1 service worker')

  assert.equal(await click('Giám sát an toàn'), true)
  await check("Boolean(document.querySelector('.safety-main'))", 'V1 safety page')
  assert.equal(await click('Điều phối tuyến'), true)
  await check("Boolean(document.querySelector('.dispatch-main'))", 'V1 dispatch simulator')

  await cdp('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true })
  assert.equal(await click('Kỹ thuật'), true)
  await check("Boolean(document.querySelector('.technical-main'))", 'V1 mobile page')
  assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'), true, 'horizontal overflow on mobile')

  const manifest = await (await fetch(base + '/manifest.webmanifest')).json()
  assert.equal(manifest.name, 'Railway Monitor')
  const exportResponse = await fetch(base + '/api/export.csv')
  assert.equal(exportResponse.status, 200)
  assert.match(exportResponse.headers.get('content-type'), /text\/csv/)
  assert.deepEqual(errors, [], 'browser runtime errors')
  console.log('V1 UI smoke passed: PWA, technical, safety, dispatch, mobile, CSV export')
} catch (error) {
  if (browserLog) console.error(browserLog)
  throw error
} finally {
  socket?.close()
  await stopProcess(chrome)
  await stopProcess(backend)
  const dataDir = path.resolve(root, 'backend', 'data') + path.sep
  if (path.resolve(profile).startsWith(dataDir)) {
    await rm(profile, { recursive: true, force: true, maxRetries: 2 }).catch(() => {})
    for (const suffix of ['', '-wal', '-shm']) {
      await rm(database + suffix, { force: true }).catch(() => {})
    }
  }
}
