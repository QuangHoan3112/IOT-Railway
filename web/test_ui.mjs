// Local Chromium smoke test. Uses the installed browser and Node 22 WebSocket.
// Run after npm run build, from any working directory.
import { spawn } from 'node:child_process'
import { mkdir, writeFile, rm } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import assert from 'node:assert/strict'

const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..')
const browser=process.env.CHROME_PATH||'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'
if(!existsSync(browser))throw Error('Set CHROME_PATH to the installed Chromium browser.')
const artifacts=path.join(root,'web','output','playwright')
await mkdir(artifacts,{recursive:true})
const token=Date.now()
const profile=path.join(root,'backend','data','browser-test-'+token)
const port=18921,debugPort=18922
const backend=spawn(process.env.PYTHON||'python',['backend/server.py'],{cwd:root,windowsHide:true,
  env:{...process.env,ESP_URL:'disabled',RAILWAY_PORT:String(port),RAILWAY_DB:path.join(root,'backend','data','browser-test-'+token+'.db')},
  stdio:'ignore'})
let chrome,ws,browserLog=''
const sleep=ms=>new Promise(r=>setTimeout(r,ms))
async function waitFor(fn,label,timeout=10000){
  const start=Date.now()
  while(Date.now()-start<timeout){try{const result=await fn();if(result)return result}catch{}await sleep(150)}
  throw Error('Timed out: '+label)
}
try{
  await waitFor(async()=> (await fetch('http://127.0.0.1:'+port+'/api/v2/status')).ok,'backend')
  chrome=spawn(browser,['--headless=new','--disable-gpu','--disable-background-networking','--no-first-run',
    '--no-default-browser-check','--remote-debugging-address=127.0.0.1','--remote-debugging-port='+debugPort,
    '--user-data-dir='+profile,'--window-size=1440,1000','about:blank'],{windowsHide:true,stdio:['ignore','ignore','pipe']})
  chrome.stderr.on('data',chunk=>{browserLog=(browserLog+chunk.toString()).slice(-3000)})
  const tab=await waitFor(async()=> (await (await fetch('http://127.0.0.1:'+debugPort+'/json/list')).json()).find(t=>t.type==='page'),'Chromium debugging endpoint')
  ws=new WebSocket(tab.webSocketDebuggerUrl)
  await new Promise((resolve,reject)=>{ws.addEventListener('open',resolve,{once:true});ws.addEventListener('error',reject,{once:true})})
  let nextId=0
  const pending=new Map(),errors=[]
  ws.addEventListener('message',e=>{
    const m=JSON.parse(e.data)
    if(m.id){pending.get(m.id)?.(m);pending.delete(m.id)}
    if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails.text+' '+(m.params.exceptionDetails.exception?.description||''))
  })
  function cdp(method,params={}){
    return new Promise((resolve,reject)=>{
      const id=++nextId
      pending.set(id,m=>m.error?reject(Error(m.error.message)):resolve(m.result))
      ws.send(JSON.stringify({id,method,params}))
    })
  }
  async function evaluate(expression){
    const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true})
    if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text)
    return r.result.value
  }
  const check=(expression,label)=>waitFor(()=>evaluate(expression),label)
  const click=label=>evaluate(`(()=>{const b=[...document.querySelectorAll('button')].find(b=>b.textContent.trim()===${JSON.stringify(label)});if(!b)return false;b.click();return true})()`)
  const select=(label,value)=>evaluate(`(()=>{const s=document.querySelector('select[aria-label="${label}"]');s.value=${JSON.stringify(value)};s.dispatchEvent(new Event('change',{bubbles:true}));return true})()`)
  const fill=(id,value)=>evaluate(`(()=>{const x=document.getElementById(${JSON.stringify(id)});x.value=${JSON.stringify(value)};x.dispatchEvent(new Event('input',{bubbles:true}));return true})()`)
  const shot=async name=>writeFile(path.join(artifacts,name+'.png'),Buffer.from((await cdp('Page.captureScreenshot',{format:'png'})).data,'base64'))
  await cdp('Runtime.enable');await cdp('Page.enable')
  await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false})
  await cdp('Page.navigate',{url:'http://127.0.0.1:'+port})
  await check("document.querySelector('.page h1')?.textContent.includes('Tổng quan')",'live homepage')
  await check("document.body.innerText.includes('Mất kết nối')",'empty offline state')
  assert.equal(await evaluate("document.body.innerText.includes('Dữ liệu mô phỏng')"),false)
  await select('Chế độ dữ liệu','demo')
  await check("document.body.innerText.includes('Dữ liệu mô phỏng') && document.querySelectorAll('canvas').length===2",'demo dashboard')
  await shot('railguard-v2-desktop')
  await click('Phân tích tín hiệu')
  await check("document.querySelector('.page h1')?.textContent==='Phân tích tín hiệu' && document.querySelectorAll('canvas').length===2",'analysis')
  await click('Y')
  await click('Cảnh báo & bảo dưỡng')
  await check("document.querySelector('.page h1')?.textContent==='Cảnh báo & bảo dưỡng' && document.body.innerText.includes('Mở chi tiết')",'maintenance')
  await click('Mở chi tiết')
  await check("Boolean(document.querySelector('[role=dialog]'))",'event detail')
  await fill('actor','Kỹ thuật viên test')
  await click('Tiếp nhận')
  await check("document.querySelector('[role=dialog]')?.innerText.includes('Tạo yêu cầu kiểm tra')",'ack')
  await click('Tạo yêu cầu kiểm tra')
  await check("Boolean(document.querySelector('#result'))",'maintenance request')
  await fill('eventNote','Đã lắp lại mối nối')
  await click('Ghi nhận kết quả kiểm tra')
  await check("document.querySelector('[role=dialog]')?.innerText.includes('Xác nhận đã kiểm tra & đóng')",'verification')
  await fill('eventNote','Đã đo lại')
  await evaluate("document.querySelector('.dialog input[type=checkbox]').click()")
  await click('Xác nhận đã kiểm tra & đóng')
  await check("document.querySelector('.toast')?.textContent.includes('Chọn mối nối chắc')",'close blocked during fault')
  await select('Kịch bản mô phỏng','normal')
  await click('Xác nhận đã kiểm tra & đóng')
  await check("document.querySelector('[role=dialog]')?.innerText.includes('Yêu cầu đã đóng')",'close after recovery')
  await evaluate("document.querySelector('.dialog button[aria-label=Đóng]').click()")
  await click('Hiệu chuẩn & thiết bị')
  await fill('motor','Motor demo')
  await evaluate("document.querySelector('.page input[type=checkbox]').click()")
  await click('Chạy hiệu chuẩn mô phỏng')
  await check("document.querySelector('.cal-progress')?.textContent.includes('Hiệu chuẩn thành công')",'demo calibration')
  await cdp('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true})
  await click('Tổng quan')
  await check("document.querySelector('.page h1')?.textContent.includes('Tổng quan')",'mobile overview')
  assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true,'horizontal overflow on mobile')
  await evaluate("document.querySelector('.toast')?.remove()")
  await shot('railguard-v2-mobile')
  await select('Chế độ dữ liệu','live')
  await check("document.body.innerText.includes('Mất kết nối') && !document.body.innerText.includes('Dữ liệu mô phỏng')",'return to live')
  await cdp('Page.navigate',{url:'http://127.0.0.1:'+port+'/v1'})
  await check("Boolean(document.querySelector('.technical-main')) && document.body.innerText.includes('Railway Monitor')",'V1 entrypoint')
  assert.deepEqual(errors,[],'browser runtime errors')
  console.log('UI smoke passed: live/offline, demo, analysis, workflow, calibration, mobile, V1')
}catch(error){
  if(browserLog)console.error(browserLog)
  throw error
}finally{
  ws?.close()
  chrome?.kill()
  backend.kill()
  await sleep(400)
  const dataDir=path.resolve(root,'backend','data')+path.sep
  if(path.resolve(profile).startsWith(dataDir)){
    await rm(profile,{recursive:true,force:true,maxRetries:2}).catch(()=>{})
    for(const suffix of ['.db','.db-wal','.db-shm'])await rm(profile+suffix,{force:true}).catch(()=>{})
  }
}
