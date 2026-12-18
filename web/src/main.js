import { createApp } from 'vue'
const legacy = ['/v1','/v1/','/technical','/safety'].includes(location.pathname)
  || ['#technical','#safety','#dispatch'].includes(location.hash)
async function mount() {
  if (legacy) {
    document.documentElement.classList.add('dark')
    await import('./style.css')
    await import('./railway.css')
    const { default: App } = await import('./App.vue')
    createApp(App).mount('#app')
  } else {
    document.documentElement.classList.remove('dark')
    document.title = 'RailGuard V2 · Giám sát đường ray'
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content','#0b1220')
    const { default: RailGuard } = await import('./RailGuard.vue')
    createApp(RailGuard).mount('#app')
  }
}
mount()
