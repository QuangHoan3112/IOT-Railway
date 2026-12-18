<script setup>
import { onMounted, onBeforeUnmount, ref, watch } from 'vue'
import Chart from 'chart.js/auto'
const props = defineProps({
  series: { type:Array, default:()=>[] },
  xUnit: { type:String,default:'' },
  yUnit: { type:String,default:'' },
  min: { type:Number,default:undefined },
  title: { type:String,default:'Biểu đồ tín hiệu' },
  small: Boolean,
})
const canvas=ref(null)
let chart
const colors=['#48d8d0','#75b7ff','#f4c56e']
function refresh(){
  if(!chart)return
  chart.data.datasets=props.series.map((s,i)=>({
    label:s.label,data:s.points,borderColor:s.color||colors[i%colors.length],
    backgroundColor:s.color||colors[i%colors.length],borderWidth:1.9,pointRadius:0,
    borderDash:s.dashed?[5,4]:[],spanGaps:false,tension:0,
  }))
  chart.options.scales.x.title={display:Boolean(props.xUnit),text:props.xUnit}
  chart.options.scales.y.title={display:Boolean(props.yUnit),text:props.yUnit}
  chart.options.scales.y.min=props.min
  chart.update('none')
}
onMounted(()=>{
  const styles=getComputedStyle(document.documentElement)
  const muted=styles.getPropertyValue('--muted').trim()||'#9aadc5'
  const line=styles.getPropertyValue('--line').trim()||'#293b52'
  chart=new Chart(canvas.value,{type:'line',data:{datasets:[]},options:{
    responsive:true,maintainAspectRatio:false,animation:false,parsing:false,
    interaction:{mode:'nearest',intersect:false,axis:'x'},
    plugins:{legend:{position:'bottom',labels:{boxWidth:17,boxHeight:2,color:muted,font:{size:11}}}},
    scales:{x:{type:'linear',grid:{display:false},ticks:{color:muted,maxTicksLimit:6}},
      y:{grid:{color:line},ticks:{color:muted,maxTicksLimit:5}}}
  }})
  refresh()
})
watch(()=>[props.series,props.xUnit,props.yUnit,props.min],refresh,{deep:true})
onBeforeUnmount(()=>chart?.destroy())
</script>
<template>
  <div class="rg-chart" :class="{small}">
    <canvas ref="canvas" role="img" :aria-label="title"/>
    <div v-if="!series.some(s=>s.points.some(p=>Number.isFinite(p.y)))" class="chart-empty">Chưa có dữ liệu đo hợp lệ</div>
  </div>
</template>
