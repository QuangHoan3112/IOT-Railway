<script setup>
import { computed, onMounted, onBeforeUnmount, ref, nextTick } from 'vue'
import { LayoutDashboard, Activity, AlertTriangle, Settings, Download, Pause, Play, X, ArrowUpRight, Check, TrainTrack, Maximize } from 'lucide-vue-next'
import RailGuardChart from './components/RailGuardChart.vue'
import { makeDemoSample, demoSpectrum, demoWave, loadDemoEvents, saveDemoEvents, recordDemo } from './lib/railguard-demo'
import './railguard-v2.css'

const pages=[
  {id:'overview',label:'Tổng quan',icon:LayoutDashboard},
  {id:'analysis',label:'Phân tích tín hiệu',icon:Activity},
  {id:'maintenance',label:'Cảnh báo & bảo dưỡng',icon:AlertTriangle},
  {id:'calibration',label:'Hiệu chuẩn & thiết bị',icon:Settings},
]
const page=ref(pages.some(p=>p.id===location.hash.slice(1))?location.hash.slice(1):'overview')
const demo=ref(false),scenario=ref('warning'),paused=ref(false),range=ref(30),axis=ref(0)
const current=ref(null),history=ref([]),spectrum=ref({}),wave=ref({}),events=ref([])
const demoEvents=ref(loadDemoEvents()), demoCalibration=ref({id:'base-demo-001',valid:true,center:.90,mad:.02,context:'Motor cố định · Demo',state:'IDLE',collected:0,target:60})
const error=ref(''),toast=ref(''),busy=ref(false),filterState=ref('ALL'),filterLevel=ref('ALL')
const selected=ref(null),actor=ref(''),note=ref(''),outcome=ref('PASS'),verify=ref(false)
const confirmCal=ref(false),motor=ref(''),calOverride=ref(null),confirmStorage=ref(false)
const modalClose=ref(null)
let timer,toastTimer,calTimer,stopped=false,generation=0,demoSeq=0
const stateLabels={NORMAL:'Bình thường',WARNING:'Cần kiểm tra',CRITICAL:'Bất thường nghiêm trọng',UNKNOWN:'Chưa đủ dữ liệu',SENSOR_ERROR:'Lỗi cảm biến'}
const workflow={OPEN:'Chờ tiếp nhận',ACKNOWLEDGED:'Đã tiếp nhận',IN_PROGRESS:'Đang kiểm tra',AWAITING_VERIFICATION:'Chờ xác minh',CLOSED:'Đã đóng'}
const reasonLabels={LOW_EXCITATION:'Nguồn rung quá yếu',SENSOR_FAIL:'Cảm biến hoặc I2C lỗi',SATURATION:'Gia tốc vượt dải đo',
  SAMPLE_GAP:'Phát hiện khoảng trống / sai lệch thời gian lấy mẫu',STALE:'Dữ liệu không còn mới',OFFLINE:'Mất kết nối thiết bị',
  BASELINE_MISSING:'Chưa có baseline hợp lệ',RATIO_ALERT:'Tỷ số vượt ngưỡng thử nghiệm V1',EWMA_DRIFT:'Tỷ số truyền rung sai lệch kéo dài',
  ML_LOOSE:'TinyML nhận diện tín hiệu giống mẫu lỏng',ML_SEVERE:'TinyML nhận diện tín hiệu bất thường nghiêm trọng',
  MODEL_UNAVAILABLE:'Chưa có mô hình TinyML đã huấn luyện',MODEL_OUT_OF_DISTRIBUTION:'Đặc trưng ngoài miền huấn luyện',
  WARMING_UP:'Đang thu đủ cửa sổ hợp lệ',EWMA_PENDING:'Đang kiểm tra sai lệch kéo dài',ML_PENDING:'Đang xác nhận dự đoán',
  RECOVERY_PENDING:'Đang xác nhận tín hiệu phục hồi',CONTEXT_MISMATCH:'Điều kiện kích rung khác baseline',
  V2_FIRMWARE_REQUIRED:'Thiết bị đang chạy V1, cần firmware V2',CALIBRATING:'Đang hiệu chuẩn',SCHEMA_MISMATCH:'Phiên bản đặc trưng không phù hợp',
  UNSTABLE_BASELINE:'Tín hiệu hiệu chuẩn không ổn định',STORAGE_ERROR:'Không lưu được baseline'}
const status=computed(()=>current.value?.measurement_state||'UNKNOWN')
const transport=computed(()=>current.value?.transport_state||'OFFLINE')
const metrics=computed(()=>current.value?.metrics||{})
const quality=computed(()=>current.value?.quality||{})
const model=computed(()=>current.value?.model||{})
const cal=computed(()=>demo.value?demoCalibration.value:calOverride.value||current.value?.calibration||{valid:false,state:'IDLE',collected:0,target:60})
const statusClass=s=>s==='NORMAL'?'normal':s==='WARNING'?'warning':s==='CRITICAL'||s==='SENSOR_ERROR'?'critical':'unknown'
const fmt=(v,n=2)=>Number.isFinite(v)?v.toFixed(n):'—'
const date=v=>v?new Date(v).toLocaleString('vi-VN'):'—'
const reasonText=codes=>(codes||[]).map(c=>reasonLabels[c]||c).join(' · ')
const sourceEvents=computed(()=>demo.value?demoEvents.value:events.value)
const filteredEvents=computed(()=>sourceEvents.value.filter(e=>(filterState.value==='ALL'||e.state===filterState.value)&&(filterLevel.value==='ALL'||e.level===filterLevel.value)))
const detail=computed(()=>sourceEvents.value.find(e=>e.id===selected.value))
const lastLabel=computed(()=>transport.value==='LIVE'?'Đang cập nhật':transport.value==='STALE'?'Dữ liệu cũ':'Mất kết nối')
const bannerTitle=computed(()=>transport.value!=='LIVE'?lastLabel.value:stateLabels[status.value]||status.value)
const bannerText=computed(()=>reasonText(current.value?.reason_codes)|| (status.value==='NORMAL'?'Tín hiệu phù hợp với baseline trên mô hình.':'Chờ dữ liệu hợp lệ từ thiết bị.'))
const metricCards=computed(()=>[
  {name:'RMS · Sensor 1',value:fmt(metrics.value.rms1),desc:'Trước mối nối · m/s²'},
  {name:'RMS · Sensor 2',value:fmt(metrics.value.rms2),desc:'Sau mối nối · m/s²'},
  {name:'Tỷ số truyền rung',value:fmt(metrics.value.ratio),desc:'Ngưỡng V1 thử nghiệm '+fmt(current.value?.v1?.threshold)},
  {name:'Health Index · tín hiệu',value:Number.isFinite(metrics.value.health_index)?Math.round(metrics.value.health_index)+'/100':'—',desc:Number.isFinite(metrics.value.health_index)?'Độ lệch so với baseline':'Chưa đủ dữ liệu'},
])
const featureRows=computed(()=>[
  ['RMS',metrics.value.rms1,metrics.value.rms2,'m/s²'],
  ['Peak',metrics.value.peak1,metrics.value.peak2,'m/s²'],
  ['Crest factor',metrics.value.crest1,metrics.value.crest2,'Không đơn vị'],
  ['Dominant frequency',metrics.value.dominant_hz_s1,metrics.value.dominant_hz_s2,'Hz'],
  ['Năng lượng 5–20 Hz',metrics.value.band1_s1,metrics.value.band1_s2,'(m/s²)²'],
  ['Năng lượng 20–45 Hz',metrics.value.band2_s1,metrics.value.band2_s2,'(m/s²)²'],
  ['Năng lượng 45–80 Hz',metrics.value.band3_s1,metrics.value.band3_s2,'Khảo sát ngoài DLPF'],
  ['Ratio',metrics.value.ratio,null,'A2/A1'],
  ['EWMA',metrics.value.ewma,null,'α = 0.2'],
])
const trend=computed(()=>{
  const end=history.value.at(-1)?.last_received
  if(!end)return []
  const origin=new Date(end).getTime()
  const rows=history.value.filter(r=>origin-new Date(r.last_received).getTime()<=range.value*1000)
  const points=key=>rows.map(r=>({x:(new Date(r.last_received).getTime()-origin)/1000,y:r.quality?.valid?r.metrics?.[key]??null:null}))
  const line=[{label:'Tỷ số R',points:points('ratio')},{label:'EWMA',points:points('ewma')}]
  const threshold=current.value?.v1?.threshold
  if(Number.isFinite(threshold))line.push({label:'Ngưỡng V1',dashed:true,points:[{x:-range.value,y:threshold},{x:0,y:threshold}]})
  return line
})
const featureHistory=computed(()=>{
  const last=history.value.at(-1)?.last_received
  if(!last)return []
  const end=new Date(last).getTime()
  return history.value.filter(r=>end-new Date(r.last_received).getTime()<=range.value*1000).slice().reverse()
})
const fft=computed(()=>{
  const s=spectrum.value
  if(!Number.isFinite(s.fs)||!s.power_s1?.length)return []
  return [s.power_s1,s.power_s2].map((values,i)=>({label:'S'+(i+1),points:values.map((y,k)=>({x:k*s.fs/(2*(values.length-1)),y}))}))
})
const waves=computed(()=>{
  const w=wave.value
  if(!w.samples?.length||!Number.isFinite(w.fs))return []
  return [0,3].map((offset,i)=>({label:'S'+(i+1),points:w.samples.map((s,k)=>({x:k*(w.stride||1)*1000/w.fs,y:s[axis.value+offset]}))}))
})
function go(id){page.value=id;location.hash=id;window.scrollTo(0,0)}
function toggleFullscreen(){
  if(document.fullscreenElement){document.exitFullscreen?.();return}
  document.documentElement.requestFullscreen?.().catch(()=>{})
}
function onHash(){const p=location.hash.slice(1);if(pages.some(x=>x.id===p))page.value=p}
function notify(message){toast.value=message;clearTimeout(toastTimer);toastTimer=setTimeout(()=>toast.value='',3200)}
async function api(path,body){
  const response=await fetch('/api/v2/'+path,{cache:'no-store',signal:AbortSignal.timeout(3500),
    ...(body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})})
  if(!response.ok){let msg='HTTP '+response.status;try{msg=(await response.json()).error||msg}catch{}throw new Error(msg)}
  return response.json()
}
function advanceDemo(){
  if(paused.value)return
  if(scenario.value==='offline'){
    current.value={...current.value,transport_state:'OFFLINE',measurement_state:'UNKNOWN',quality:{...current.value?.quality,valid:false},reason_codes:['OFFLINE']}
    return
  }
  const s=makeDemoSample(scenario.value,++demoSeq,current.value,demoCalibration.value)
  current.value=s
  history.value=[...history.value,s].slice(-150)
  spectrum.value=demoSpectrum(s);wave.value=demoWave(s)
  recordDemo(demoEvents.value,s)
}
async function poll(){
  const token=generation
  if(demo.value)advanceDemo()
  else{
    try{
      const data=await api('status')
      if(token!==generation||stopped)return
      current.value=data;error.value=''
      if(calOverride.value && data.calibration?.job_id===calOverride.value.job_id &&
        (data.calibration?.state===calOverride.value.state||['SUCCESS','FAILED'].includes(data.calibration?.state)) &&
        (calOverride.value.state==='RUNNING'||data.calibration?.id===calOverride.value.id))calOverride.value=null
      const parts=await Promise.allSettled([api('history?limit=150'),api('events'),api('spectrum'),api('window')])
      if(token!==generation||stopped)return
      if(parts[0].status==='fulfilled')history.value=parts[0].value
      if(parts[1].status==='fulfilled')events.value=parts[1].value
      if(parts[2].status==='fulfilled'&&parts[2].value.seq===data.seq)spectrum.value=parts[2].value
      if(parts[3].status==='fulfilled'&&parts[3].value.seq===data.seq)wave.value=parts[3].value
      if(data.transport_state==='LIVE'&&!data.quality?.valid){spectrum.value={};wave.value={}}
      if(parts.some(p=>p.status==='rejected'))error.value='Một số dữ liệu lịch sử chưa tải được.'
    }catch(e){
      if(token!==generation||stopped)return
      error.value='Không kết nối được backend. '+e.message
      current.value={...current.value,measurement_state:'UNKNOWN',transport_state:'OFFLINE',quality:{valid:false},reason_codes:['OFFLINE']}
    }
  }
  if(!stopped&&token===generation)timer=setTimeout(poll,1280)
}
function changeMode(value){
  ++generation;clearTimeout(timer);clearInterval(calTimer)
  demo.value=value;paused.value=false;current.value=null;history.value=[];spectrum.value={};wave.value={};error.value=''
  selected.value=null;calOverride.value=null;confirmCal.value=false;confirmStorage.value=false
  if(value&&scenario.value==='offline')scenario.value='warning'
  if(value){
    if(demoCalibration.value.state==='RUNNING')demoCalibration.value={...demoCalibration.value,state:'IDLE',collected:0}
    const past=Date.now()
    for(let i=30;i>0;i--){
      const s=makeDemoSample(i>15?'normal':'warning',++demoSeq,history.value.at(-1),demoCalibration.value,new Date(past-i*1280).toISOString())
      history.value.push(s)
    }
  }
  poll()
}
function changeScenario(){
  if(!demo.value)return
  const was=paused.value;paused.value=false;advanceDemo();paused.value=was
  if(scenario.value==='offline'&&current.value)recordDemo(demoEvents.value,{...current.value,last_received:new Date().toISOString()})
  notify('Đã chuyển kịch bản mô phỏng.')
}
function openEvent(id){selected.value=id;note.value='';outcome.value='PASS';verify.value=false;nextTick(()=>modalClose.value?.focus())}
function closeEvent(){selected.value=null}
function onKey(e){if(e.key==='Escape')closeEvent()}
const nextAction=computed(()=>({OPEN:'Tiếp nhận',ACKNOWLEDGED:'Tạo yêu cầu kiểm tra',IN_PROGRESS:'Ghi nhận kết quả kiểm tra',AWAITING_VERIFICATION:'Xác nhận đã kiểm tra & đóng'})[detail.value?.state])
async function updateEvent(){
  const e=detail.value;if(!e)return
  if(!actor.value.trim()){notify('Vui lòng nhập người xử lý.');return}
  const target={OPEN:'ACKNOWLEDGED',ACKNOWLEDGED:'IN_PROGRESS',IN_PROGRESS:outcome.value==='PASS'?'AWAITING_VERIFICATION':'IN_PROGRESS',AWAITING_VERIFICATION:'CLOSED'}[e.state]
  if(['IN_PROGRESS','AWAITING_VERIFICATION'].includes(e.state)&&!note.value.trim()){notify('Vui lòng ghi rõ kết quả hoặc căn cứ xác minh.');return}
  if(target==='CLOSED'&&!verify.value){notify('Cần xác nhận đã kiểm tra lại.');return}
  busy.value=true
  try{
    if(demo.value){
      if(target==='CLOSED'&&(scenario.value!=='normal'||transport.value!=='LIVE'||!e.end))throw Error('Chọn mối nối chắc và chờ dữ liệu phục hồi để xác minh.')
      e.state=target;e.actions.push({actor:actor.value.trim(),time:new Date().toISOString(),note:note.value.trim(),state:target,
        outcome:target==='CLOSED'?'VERIFIED':outcome.value})
      saveDemoEvents(demoEvents.value)
    }else{
      await api('events/'+e.id+'/'+(e.state==='OPEN'?'ack':'maintenance'),{actor:actor.value,note:note.value,state:target,outcome:outcome.value,confirmed:verify.value})
      events.value=await api('events')
    }
    note.value='';verify.value=false;notify('Đã cập nhật yêu cầu bảo dưỡng.')
  }catch(e){notify(e.message)}finally{busy.value=false}
}
async function calibrate(rollback=false){
  if(!confirmCal.value)return
  if(!motor.value.trim()&&!rollback){notify('Nhập điều kiện motor trước khi hiệu chuẩn.');return}
  if(demo.value){
    if(scenario.value!=='normal'||paused.value){notify('Chọn mối nối chắc và tiếp tục mô phỏng.');return}
    demoCalibration.value={...demoCalibration.value,state:'RUNNING',collected:0,context:motor.value||demoCalibration.value.context}
    clearInterval(calTimer)
    calTimer=setInterval(()=>{
      if(scenario.value!=='normal'){clearInterval(calTimer);demoCalibration.value={...demoCalibration.value,state:'FAILED',reason:'CONTEXT_MISMATCH'};return}
      demoCalibration.value={...demoCalibration.value,collected:Math.min(60,demoCalibration.value.collected+6)}
      if(demoCalibration.value.collected===60){
        clearInterval(calTimer);demoCalibration.value={...demoCalibration.value,state:'SUCCESS',id:'base-demo-'+String(Date.now()).slice(-5),valid:true}
        confirmCal.value=false;notify('Hiệu chuẩn mô phỏng hoàn thành.')
      }
    },180)
    return
  }
  busy.value=true
  try{calOverride.value=await api('calibration/'+(rollback?'rollback':'start'),{confirmed:true,context:motor.value});confirmCal.value=false;notify(rollback?'Đã khôi phục baseline.':'Đã bắt đầu hiệu chuẩn trên thiết bị.')}
  catch(e){notify(e.message)}finally{busy.value=false}
}
async function initStorage(){
  if(!confirmStorage.value||demo.value)return
  busy.value=true
  try{await api('storage/init',{confirmed:true});confirmStorage.value=false;notify('Thiết bị đang khởi tạo vùng lưu hiệu chuẩn.')}
  catch(e){notify(e.message)}finally{busy.value=false}
}
function exportCsv(kind='telemetry'){
  if(!demo.value){location.href='/api/v2/export.csv?kind='+kind;return}
  let rows
  if(kind==='events')rows=[['mode','id','time','level','state','reason_codes','actions'],...demoEvents.value.map(e=>['DEMO',e.id,e.start,e.level,e.state,e.reason_codes.join(';'),JSON.stringify(e.actions)])]
  else rows=[['mode','seq','time','rms1','rms2','ratio','ewma','health_index','state'],...history.value.map(s=>['DEMO',s.seq,s.last_received,s.metrics.rms1,s.metrics.rms2,s.metrics.ratio,s.metrics.ewma,s.metrics.health_index,s.measurement_state])]
  const content=rows.map(r=>r.map(v=>'"'+String(v??'').replaceAll('"','""')+'"').join(',')).join('\n')
  const url=URL.createObjectURL(new Blob(['\ufeff'+content],{type:'text/csv;charset=utf-8'}))
  const a=document.createElement('a');a.href=url;a.download='railguard_demo_'+kind+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
}
onMounted(()=>{window.addEventListener('hashchange',onHash);window.addEventListener('keydown',onKey);poll()})
onBeforeUnmount(()=>{stopped=true;++generation;clearTimeout(timer);clearTimeout(toastTimer);clearInterval(calTimer);window.removeEventListener('hashchange',onHash);window.removeEventListener('keydown',onKey)})
</script>

<template>
  <div class="shell">
    <header class="top">
      <div class="brand">
        <span class="brand-icon" aria-hidden="true"><TrainTrack :size="25"/></span>
        <div class="brand-copy"><h1>RailGuard</h1><p>JOINT 01 · GIÁM SÁT LIÊN KẾT ĐƯỜNG RAY</p></div>
      </div>
      <div class="header-actions">
        <span class="device-pill" :class="transport==='LIVE'?'online':'offline'" :aria-label="transport==='LIVE'?'Thiết bị online':'Thiết bị offline'">
          <span>{{transport==='LIVE'?'Thiết bị online':'Thiết bị offline'}}</span>
        </span>
        <div class="top-actions">
          <span v-if="demo" class="demo">Dữ liệu mô phỏng</span>
          <select aria-label="Chế độ dữ liệu" :value="demo?'demo':'live'" @change="changeMode($event.target.value==='demo')"><option value="live">Live</option><option value="demo">Demo</option></select>
          <template v-if="demo">
            <select aria-label="Kịch bản mô phỏng" v-model="scenario" @change="changeScenario"><option value="warning">Mối nối lỏng</option><option value="normal">Mối nối chắc</option><option value="critical">Gián đoạn</option><option value="noise">Nguồn rung yếu</option><option value="error">Lỗi cảm biến</option><option value="offline">Mất kết nối</option></select>
            <button class="button inline" @click="paused=!paused"><component :is="paused?Play:Pause" :size="14"/>{{paused?'Tiếp tục':'Tạm dừng'}}</button>
          </template>
        </div>
      </div>
    </header>
    <nav class="desktop-nav" aria-label="Điều hướng chính">
      <button v-for="p in pages" :key="p.id" class="nav-button" :class="{active:page===p.id}" :aria-current="page===p.id?'page':undefined" @click="go(p.id)">
        <component :is="p.icon" :size="18" aria-hidden="true"/>{{p.label}}
      </button>
      <button class="button fullscreen-button" @click="toggleFullscreen"><Maximize :size="16"/> Toàn màn hình</button>
      <a href="/v1" class="v1-link">Mở phiên bản V1 <ArrowUpRight :size="14"/></a>
    </nav>
    <main class="main">
      <div v-if="error" class="error-strip" role="alert">{{error}}</div>
      <section v-if="page==='overview'" class="page">
        <div class="pagehead"><div><h1>Tổng quan hệ thống</h1><p class="sub">Giám sát tình trạng mối nối · J-001 · Mô hình phòng thí nghiệm</p></div>
          <div class="inline"><span class="status" :class="transport==='LIVE'?'normal':'unknown'"><span class="dot"/>{{paused&&demo?'Tạm dừng demo':lastLabel}}</span>
          <span class="tiny">Cập nhật: {{date(current?.last_received)}}</span><button class="button inline" @click="exportCsv()"><Download :size="15"/> Xuất CSV</button></div>
        </div>
        <div class="banner" :class="statusClass(status)" role="status"><div class="sign"><Check v-if="status==='NORMAL'" :size="24"/><AlertTriangle v-else :size="24"/></div>
          <div><strong>{{bannerTitle}}</strong><p>{{bannerText}}</p></div><button class="button right" @click="go('maintenance')">Xem cảnh báo</button>
        </div>
        <div v-if="transport!=='LIVE'&&current?.last_received" class="notice last-known">Các số đo bên dưới thuộc lần cập nhật cuối. Trạng thái đo hiện tại chưa xác định.</div>
        <div class="metrics"><article v-for="(m,i) in metricCards" :key="m.name" class="panel"><div class="metric-name">{{m.name}}</div><div class="metric-num">{{m.value}}</div>
          <div v-if="i===3" class="progress"><i :style="{width:(metrics.health_index||0)+'%',background:status==='CRITICAL'?'#c43b44':status==='WARNING'?'#b77518':'#087f83'}"/></div><div class="metric-detail">{{m.desc}}</div></article></div>
        <div class="grid-main"><article class="panel"><div class="between panel-title"><div><h2>Xu hướng truyền rung</h2><p class="tiny">Tỷ số A2/A1 và đường EWMA</p></div><div class="segments"><button v-for="r in [30,60,120]" :key="r" :class="{active:range===r}" @click="range=r">{{r===30?'30s':r===60?'1m':'2m'}}</button></div></div>
          <RailGuardChart :series="trend" x-unit="Giây từ mẫu cuối" :min="0" title="Xu hướng tỷ số truyền rung"/>
        </article><article class="panel"><div class="between panel-title"><h2>Phân tích tại biên</h2><span class="status info">TinyML</span></div>
          <div class="modelbox"><div class="tiny">Trạng thái dự đoán · Decision Tree</div><div class="value">{{model.state||'UNAVAILABLE'}}</div><div class="tiny">{{model.available?'Kết quả phân loại tín hiệu':'Chưa có model đã huấn luyện'}}</div></div>
          <div class="kv"><span>EWMA</span><b>{{fmt(metrics.ewma)}}</b></div><div class="kv"><span>Chất lượng tín hiệu</span><b>{{quality.valid?'Hợp lệ':'Không hợp lệ'}}</b></div>
          <div class="kv"><span>Baseline</span><b>{{cal.id||'Chưa hiệu chuẩn'}}</b></div><div class="kv"><span>Model</span><b>{{model.id||'UNAVAILABLE'}}</b></div>
          <button class="link-btn" @click="go('analysis')">Xem phân tích chi tiết</button>
        </article></div>
        <div class="grid-main"><article class="panel"><div class="between panel-title"><div><h2>Phổ tần số FFT</h2><p class="tiny">256 mẫu · 200 Hz mục tiêu · 2 cảm biến</p></div><button class="link-btn" @click="go('analysis')">Chi tiết</button></div>
          <RailGuardChart :series="fft" x-unit="Hz" y-unit="PSD" :min="0" small title="Phổ FFT S1 và S2"/></article>
          <article class="panel"><div class="between panel-title"><h2>Thiết bị J-001</h2><span class="status" :class="transport==='LIVE'?'normal':'unknown'">{{transport}}</span></div>
            <div class="rail"><div/><div class="joint" :style="{background:status==='NORMAL'?'#16845f':status==='CRITICAL'?'#c43b44':'#e2a346'}"/><div/></div>
            <div class="kv"><span>Sensor 1 · 0x68</span><b>{{transport!=='LIVE'?'Không rõ':quality.sensor1_ok===true?'Kết nối':quality.sensor1_ok===false?'Lỗi I2C':'Chưa rõ'}}</b></div>
            <div class="kv"><span>Sensor 2 · 0x69</span><b>{{transport!=='LIVE'?'Không rõ':quality.sensor2_ok===true?'Kết nối':quality.sensor2_ok===false?'Lỗi I2C':'Chưa rõ'}}</b></div>
            <div class="kv"><span>Sampling rate</span><b>{{fmt(quality.sample_rate_hz,1)}} Hz</b></div><div class="kv"><span>Firmware</span><b>{{current?.firmware||'—'}}</b></div><button class="link-btn" @click="go('calibration')">Thiết lập & kiểm tra</button>
          </article></div>
        <article class="panel"><div class="between panel-title"><h2>Cảnh báo gần đây</h2><button class="link-btn" @click="go('maintenance')">Tất cả cảnh báo</button></div>
          <div class="table-wrap"><table><thead><tr><th>Thời điểm</th><th>Mối nối</th><th>Mức độ</th><th>Nội dung</th><th>Trạng thái xử lý</th><th/></tr></thead><tbody>
            <tr v-for="e in sourceEvents.slice(0,4)" :key="e.id"><td>{{date(e.start)}}</td><td>{{e.node}}</td><td><span class="status" :class="statusClass(e.level)">{{e.level}}</span></td><td class="wrap-cell">{{reasonText(e.reason_codes)}}</td><td>{{workflow[e.state]}}</td><td><button class="link-btn" @click="openEvent(e.id)">Chi tiết</button></td></tr>
            <tr v-if="!sourceEvents.length"><td colspan="6" class="empty">Chưa có cảnh báo</td></tr>
          </tbody></table></div>
        </article>
      </section>
      <section v-else-if="page==='analysis'" class="page">
        <div class="pagehead"><div><h1>Phân tích tín hiệu</h1><p class="sub">Đặc trưng miền thời gian và tần số · J-001</p></div><button class="button inline" @click="exportCsv()"><Download :size="15"/> Xuất dữ liệu CSV</button></div>
        <div v-if="transport!=='LIVE'" class="notice last-known">Trạng thái {{transport}} · Mẫu cuối {{date(current?.last_received)}}</div>
        <div class="grid-equal"><article class="panel"><div class="between panel-title"><div><h2>Gia tốc theo thời gian</h2><p class="tiny">{{demo?'Dạng sóng mô phỏng':'256 mẫu gần nhất'}} · m/s²</p></div><div class="segments"><button v-for="(a,i) in ['X','Y','Z']" :key="a" :class="{active:axis===i}" @click="axis=i">{{a}}</button></div></div>
          <RailGuardChart :series="waves" x-unit="ms" y-unit="m/s²" title="Dạng sóng gia tốc"/></article>
          <article class="panel"><h2>Phân tích phổ FFT</h2><p class="tiny">Hann Window · FFT 256 mẫu · PSD một phía</p><RailGuardChart :series="fft" x-unit="Hz" y-unit="PSD" :min="0" title="Phổ công suất"/></article></div>
        <article class="panel"><div class="between panel-title"><h2>Đặc trưng đầu vào mô hình</h2><span class="status" :class="quality.valid?'normal':'unknown'">{{quality.valid?'Dữ liệu hợp lệ':'Chất lượng không hợp lệ'}}</span></div>
          <div class="table-wrap"><table><thead><tr><th>Đặc trưng</th><th>Sensor 1</th><th>Sensor 2</th><th>Đơn vị / ghi chú</th></tr></thead><tbody>
            <tr v-for="r in featureRows" :key="r[0]"><td>{{r[0]}}</td><td>{{fmt(r[1],4)}}</td><td>{{fmt(r[2],4)}}</td><td>{{r[3]}}</td></tr>
          </tbody></table></div><p class="notice">Health Index biểu thị độ lệch tín hiệu so với baseline. Dải 45–80 Hz cần kiểm chứng thêm với bộ lọc cảm biến hiện tại.</p>
        </article>
        <article class="panel analysis-history"><div class="between panel-title"><h2>Lịch sử đặc trưng</h2><div class="segments"><button v-for="r in [30,60,120]" :key="r" :class="{active:range===r}" @click="range=r">{{r===30?'30s':r===60?'1m':'2m'}}</button></div></div>
          <div class="table-wrap"><table><thead><tr><th>Thời điểm</th><th>RMS 1</th><th>RMS 2</th><th>Ratio</th><th>EWMA</th><th>Chất lượng</th><th>Trạng thái</th></tr></thead><tbody>
            <tr v-for="r in featureHistory" :key="r.boot_id+':'+r.seq"><td>{{date(r.last_received)}}</td><td>{{fmt(r.metrics?.rms1,4)}}</td><td>{{fmt(r.metrics?.rms2,4)}}</td><td>{{fmt(r.metrics?.ratio,4)}}</td><td>{{fmt(r.metrics?.ewma,4)}}</td><td>{{r.quality?.valid?'Hợp lệ':'Không hợp lệ'}}</td><td><span class="status" :class="statusClass(r.measurement_state)">{{r.measurement_state}}</span></td></tr>
            <tr v-if="!featureHistory.length"><td colspan="7" class="empty">Chưa có dữ liệu lịch sử</td></tr>
          </tbody></table></div>
        </article>
      </section>
      <section v-else-if="page==='maintenance'" class="page">
        <div class="pagehead"><div><h1>Cảnh báo & bảo dưỡng</h1><p class="sub">Tiếp nhận cảnh báo và xác minh kết quả kiểm tra mối nối</p></div><button class="button inline" @click="exportCsv('events')"><Download :size="15"/> Xuất sự kiện CSV</button></div>
        <div class="metrics"><article v-for="s in ['OPEN','ACKNOWLEDGED','IN_PROGRESS','CLOSED']" :key="s" class="panel"><div class="metric-name">{{s==='IN_PROGRESS'?'Đang xử lý':workflow[s]}}</div>
          <div class="metric-num">{{sourceEvents.filter(e=>e.state===s||(s==='IN_PROGRESS'&&e.state==='AWAITING_VERIFICATION')).length}}</div><div class="metric-detail">{{demo?'Sự kiện mô phỏng':'Sự kiện thiết bị'}}</div></article></div>
        <article class="panel"><div class="between panel-title"><h2>Danh sách cảnh báo</h2><span class="tiny">J-001</span></div>
          <div class="filters"><select v-model="filterState" aria-label="Trạng thái xử lý"><option value="ALL">Tất cả trạng thái</option><option v-for="(label,key) in workflow" :key="key" :value="key">{{label}}</option></select>
            <select v-model="filterLevel" aria-label="Mức cảnh báo"><option value="ALL">Tất cả mức độ</option><option v-for="s in ['WARNING','CRITICAL','UNKNOWN','SENSOR_ERROR']" :key="s">{{s}}</option></select></div>
          <div class="table-wrap"><table><thead><tr><th>ID / Thời điểm</th><th>Mức độ</th><th>Nội dung</th><th>Xử lý</th><th>Chi tiết</th></tr></thead><tbody>
            <tr v-for="e in filteredEvents" :key="e.id"><td><b>{{typeof e.id==='number'?'EV-'+String(e.id).padStart(3,'0'):e.id}}</b><br/><span class="tiny">{{date(e.start)}}</span></td><td><span class="status" :class="statusClass(e.level)">{{e.level}}</span></td><td class="wrap-cell">{{reasonText(e.reason_codes)}}</td><td>{{workflow[e.state]}}</td><td><button class="link-btn" @click="openEvent(e.id)">Mở chi tiết</button></td></tr>
            <tr v-if="!filteredEvents.length"><td colspan="5" class="empty">Không có sự kiện phù hợp</td></tr>
          </tbody></table></div>
        </article><div class="notice last-known">Cần ghi nhận kết quả kiểm tra và đo lại sau bảo dưỡng trước khi xác nhận đóng yêu cầu.</div>
      </section>
      <section v-else class="page">
        <div class="pagehead"><div><h1>Hiệu chuẩn & thiết bị</h1><p class="sub">Cấu hình mô hình, chất lượng dữ liệu và baseline</p></div></div>
        <div class="grid-equal"><article class="panel"><h2 class="panel-title">Thông số thiết bị</h2>
          <div class="kv"><span>Node ID</span><b>J-001</b></div><div class="kv"><span>Vi điều khiển</span><b>ESP8266 · NodeMCU</b></div><div class="kv"><span>MPU6500</span><b>0x68 · 0x69</b></div>
          <div class="kv"><span>Sampling rate thực</span><b>{{fmt(quality.sample_rate_hz,1)}} Hz</b></div><div class="kv"><span>RMS / FFT window</span><b>100 / 256 mẫu</b></div>
          <div class="kv"><span>Median / EWMA</span><b>5 cửa sổ / α = 0.2</b></div><div class="kv"><span>Firmware / schema</span><b>{{current?.firmware||'—'}} / {{current?.feature_schema||'—'}}</b></div>
          <div class="kv"><span>Model version</span><b>{{model.id||'UNAVAILABLE'}}</b></div><div class="kv"><span>Data quality</span><b>{{quality.valid?'Hợp lệ':'Không hợp lệ'}}</b></div>
          <div class="kv"><span>Mẫu bỏ lỡ / Serial</span><b>{{quality.samples_dropped??'—'}} / {{quality.serial_dropped??'—'}}</b></div><div class="kv"><span>Free heap</span><b>{{current?.heap_free??'—'}} byte</b></div>
          <div class="kv"><span>DSP elapsed / CPU</span><b>{{fmt(current?.dsp_elapsed_us/1000,1)}} / {{fmt(current?.dsp_cpu_us/1000,1)}} ms</b></div>
          <div class="kv"><span>Lấy mẫu trễ tối đa</span><b>{{quality.max_lateness_us??'—'}} µs</b></div>
          <div class="kv"><span>Cập nhật cuối</span><b>{{date(current?.last_received)}}</b></div>
        </article><article class="panel"><div class="between panel-title"><h2>Baseline hiệu chuẩn</h2><span class="status" :class="cal.valid?'normal':'unknown'">{{cal.valid?'Đã hiệu chuẩn':'Chưa hiệu chuẩn'}}{{demo?' · Demo':''}}</span></div>
          <div class="kv"><span>Baseline ID</span><b>{{cal.id||'—'}}</b></div><div class="kv"><span>Tỷ số chuẩn</span><b>{{fmt(cal.center,4)}}</b></div><div class="kv"><span>MAD</span><b>{{fmt(cal.mad,4)}}</b></div>
          <div class="kv"><span>Điều kiện motor</span><b>{{cal.context||'—'}}</b></div>
          <div class="field"><label for="motor">Điều kiện kích rung</label><input id="motor" v-model="motor" placeholder="Ví dụ: motor 5V, gá cố định" maxlength="63"/></div>
          <div class="field check"><label><input type="checkbox" v-model="confirmCal"/> Tôi xác nhận mối nối chắc và cảm biến sẵn sàng.</label></div>
          <div class="inline"><button class="button primary" :disabled="!confirmCal||busy||cal.state==='RUNNING'||(!demo&&(transport!=='LIVE'||!quality.valid||cal.storage_ready===false))" @click="calibrate()">{{demo?'Chạy hiệu chuẩn mô phỏng':'Chạy hiệu chuẩn'}}</button>
          <button v-if="!demo" class="button" :disabled="!confirmCal||busy||!cal.valid||cal.state==='RUNNING'||transport!=='LIVE'" @click="calibrate(true)">Khôi phục baseline cũ</button></div>
          <div class="progress"><i :style="{width:Math.min(100,(cal.collected||0)*100/(cal.target||60))+'%'}"/></div>
          <p class="tiny cal-progress">{{cal.state==='RUNNING'?'Đang thu cửa sổ hợp lệ':cal.state==='SUCCESS'?'Hiệu chuẩn thành công':cal.state==='FAILED'?'Hiệu chuẩn thất bại':cal.state==='SAVING'?'Đang lưu':cal.state==='STORAGE_INITIALIZING'?'Đang khởi tạo LittleFS':'Sẵn sàng'}} · {{cal.collected||0}}/{{cal.target||60}} {{reasonText(cal.reason?[cal.reason]:[])}}</p>
          <p class="notice">Hiệu chuẩn cần nguồn rung ổn định và ít nhất 60 cửa sổ hợp lệ. Baseline cũ được giữ khi không đủ dữ liệu.</p>
          <div v-if="!demo&&cal.storage_ready===false" class="notice storage-init">
            <b>Vùng lưu LittleFS chưa được khởi tạo.</b>
            <p>Khởi tạo sẽ định dạng vùng LittleFS trên ESP và xóa dữ liệu cũ trong vùng này.</p>
            <div class="field check"><label><input type="checkbox" v-model="confirmStorage"/> Tôi xác nhận cho phép khởi tạo vùng lưu.</label></div>
            <button class="button" :disabled="!confirmStorage||busy||transport!=='LIVE'||cal.state==='STORAGE_INITIALIZING'" @click="initStorage">Khởi tạo vùng lưu</button>
          </div>
        </article></div>
      </section>
      <footer class="rg-footer">RailGuard V2 · Nguyên mẫu giám sát mối nối trong phòng thí nghiệm</footer>
    </main>
    <nav class="mobile-tabbar" aria-label="Chọn màn hình giám sát">
      <button v-for="p in pages" :key="p.id" type="button" :class="{active:page===p.id}" :aria-current="page===p.id?'page':undefined" @click="go(p.id)">
        <component :is="p.icon" :size="20" aria-hidden="true"/><span>{{p.id==='maintenance'?'Cảnh báo':p.id==='calibration'?'Thiết bị':p.label}}</span>
      </button>
    </nav>
    <div v-if="detail" class="modal" @click.self="closeEvent"><section class="dialog" role="dialog" aria-modal="true" aria-labelledby="event-title">
      <div class="between"><h2 id="event-title">{{typeof detail.id==='number'?'EV-'+String(detail.id).padStart(3,'0'):detail.id}} · J-001</h2><button ref="modalClose" class="button" aria-label="Đóng" @click="closeEvent"><X :size="18"/></button></div>
      <div class="inline detail-status"><span class="status" :class="statusClass(detail.level)">{{detail.level}}</span><span class="status info">{{workflow[detail.state]}}</span></div>
      <h3>{{reasonText(detail.reason_codes)}}</h3><div class="kv"><span>Tỷ số rung lúc cảnh báo</span><b>{{fmt(detail.snapshot?.metrics?.ratio)}}</b></div>
      <div class="kv"><span>Baseline / Model</span><b>{{detail.snapshot?.calibration?.id||'—'}} / {{detail.snapshot?.model?.id||'—'}}</b></div>
      <div class="timeline"><div><b>Mở cảnh báo</b><p class="tiny">{{date(detail.start)}}</p></div><div v-for="(a,i) in detail.actions" :key="i"><b>{{workflow[a.state]}} · {{a.actor}}</b><p>{{a.note}}</p><p class="tiny">{{date(a.time)}} {{a.outcome||''}}</p></div></div>
      <template v-if="nextAction"><div class="field"><label for="actor">Người xử lý</label><input id="actor" v-model="actor" maxlength="100"/></div><div class="field"><label for="eventNote">Ghi chú xử lý</label><textarea id="eventNote" v-model="note" placeholder="Kết quả kiểm tra, thông tin xác minh..."/></div>
        <div v-if="detail.state==='IN_PROGRESS'" class="field"><label for="result">Kết quả kiểm tra</label><select id="result" v-model="outcome"><option value="PASS">Đạt · chờ đo xác minh</option><option value="FAIL">Chưa đạt · tiếp tục xử lý</option></select></div>
        <div v-if="detail.state==='AWAITING_VERIFICATION'" class="field check"><label><input type="checkbox" v-model="verify"/> Tôi xác nhận đã kiểm tra lại mối nối.</label></div>
        <button class="button primary" :disabled="busy" @click="updateEvent">{{nextAction}}</button></template>
      <p v-else class="notice">Yêu cầu đã đóng.</p>
      <p class="tiny modal-foot">Trạng thái đo cập nhật độc lập theo dữ liệu cảm biến.</p>
    </section></div>
    <div v-if="toast" role="status" class="toast">{{toast}}</div>
  </div>
</template>
