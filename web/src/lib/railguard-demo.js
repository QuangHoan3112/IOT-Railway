// Explicit demonstration data. This module never calls the device or live APIs.
export const scenarios = {
  warning: { ratio: .63, state: 'WARNING', prediction: 'LOOSE', reasons: ['EWMA_DRIFT','ML_LOOSE'] },
  normal: { ratio: .90, state: 'NORMAL', prediction: 'NORMAL', reasons: [] },
  critical: { ratio: .28, state: 'CRITICAL', prediction: 'DISCONNECTED', reasons: ['RATIO_ALERT','ML_SEVERE'] },
  noise: { ratio: null, state: 'UNKNOWN', prediction: 'UNKNOWN', reasons: ['LOW_EXCITATION'] },
  error: { ratio: null, state: 'SENSOR_ERROR', prediction: 'UNAVAILABLE', reasons: ['SENSOR_FAIL'] },
  offline: { ratio: null, state: 'UNKNOWN', prediction: 'UNAVAILABLE', reasons: ['OFFLINE'] },
}
const now = () => new Date().toISOString()
const key = 'railguard-v2-demo-events'
export function loadDemoEvents() {
  try { const value=JSON.parse(localStorage.getItem(key) || '[]');return Array.isArray(value)?value:[] } catch { return [] }
}
export function saveDemoEvents(events) {
  try { localStorage.setItem(key,JSON.stringify(events)) } catch { /* private storage unavailable */ }
}
export function makeDemoSample(scenario,seq,previous,calibration,time=now()) {
  const c=scenarios[scenario]
  const valid=c.ratio!==null
  const a=valid?1.82+.05*Math.sin(seq*.4):scenario==='noise'?.04:null
  const ratio=valid?c.ratio+.017*Math.sin(seq*.77):null
  const ewma=valid?(previous?.metrics?.ewma==null?ratio:.2*ratio+.8*previous.metrics.ewma):null
  const b=valid?a*ratio:null
  const metrics={rms1:a,rms2:b,ratio,ewma,health_index:valid?Math.round(Math.max(0,100-100*Math.abs(ewma-.90)/.67)):null,
    peak1:valid?a*1.6:null,peak2:valid?b*1.7:null,crest1:valid?1.6:null,crest2:valid?1.7:null,
    dominant_hz_s1:valid?32.03:null,dominant_hz_s2:valid?32.03:null,
    band1_s1:valid?.16:null,band1_s2:valid?.16*ratio:null,
    band2_s1:valid?3.2:null,band2_s2:valid?3.2*ratio:null,
    band3_s1:valid?.06:null,band3_s2:valid?.06*ratio:null}
  return {node_id:'J-001',boot_id:'DEMO',seq,last_received:time,firmware:'V2 · Demo',mode:'DEMO',
    measurement_state:c.state,transport_state:scenario==='offline'?'OFFLINE':'LIVE',metrics,
    quality:{valid,sample_rate_hz:scenario==='offline'?null:200,sensor1_ok:scenario==='offline'?null:true,
      sensor2_ok:scenario==='offline'?null:scenario!=='error',samples_dropped:0,serial_dropped:0,dsp_missed:0},
    model:{available:valid,id:'tree-demo',state:c.prediction,score:null},calibration:{...calibration},
    v1:{threshold:.45,ratio,status:valid?(ratio<.45?'ABNORMAL':'NORMAL'):'WARMING_UP'},reason_codes:c.reasons}
}
export function demoSpectrum(sample) {
  if(!sample?.quality.valid)return {}
  const power=Array.from({length:129},(_,i)=>.008+3*Math.exp(-(((i-41)/4)**2))+.15*Math.exp(-(((i-15)/3)**2)))
  return {seq:sample.seq,fs:200,power_s1:power,power_s2:power.map(v=>v*sample.metrics.ratio**2)}
}
export function demoWave(sample) {
  if(!sample?.quality.valid)return {}
  return {seq:sample.seq,fs:200,stride:1,samples:Array.from({length:256},(_,i)=>{
    const x=Math.sin(2*Math.PI*32*i/200)*1.6
    return [x,x*.67,x*.42,x*sample.metrics.ratio,x*.67*sample.metrics.ratio,x*.42*sample.metrics.ratio]
  })}
}
export function recordDemo(events,sample) {
  const state=sample.measurement_state
  if(state==='NORMAL') {
    for(const e of events) if(!e.end)e.end=sample.last_received
  } else {
    const kind=['WARNING','CRITICAL'].includes(state)?'physical':'quality'
    const active=events.find(e=>!e.end&&e.kind===kind)
    if(active) {
      if(state==='CRITICAL')active.level=state
      active.reason_codes=[...new Set([...active.reason_codes,...sample.reason_codes])]
    } else events.unshift({id:'DEMO-'+Date.now(),node:'J-001',kind,start:sample.last_received,end:null,
      level:state,state:'OPEN',reason_codes:[...sample.reason_codes],snapshot:JSON.parse(JSON.stringify(sample)),
      actions:[]})
  }
  saveDemoEvents(events)
}
