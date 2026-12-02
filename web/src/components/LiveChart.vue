<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import Chart from 'chart.js/auto'

const props = defineProps({
  rows: {
    type: Array,
    default: () => [],
  },
  kind: {
    type: String,
    required: true,
  },
})

const canvas = ref(null)
let chart

function updateChart() {
  if (!chart) return

  const rows = props.rows
  const keys = props.kind === 'rms'
    ? ['a1', 'a2']
    : ['ratio', 'filtered_ratio', 'threshold']

  chart.data.labels = rows.map((row) =>
    new Date(row.received_at).toLocaleTimeString('vi-VN'),
  )

  chart.data.datasets.forEach((dataset, index) => {
    dataset.data = rows.map((row) =>
      Number.isFinite(row[keys[index]]) ? row[keys[index]] : null,
    )
  })

  chart.update('none')
}

function createChart() {
  const datasets = props.kind === 'rms'
    ? [
        ['S1', '#60a5fa'],
        ['S2', '#fb923c'],
      ]
    : [
        ['R tức thời', '#60a5fa'],
        ['R trung vị', '#34d399'],
        ['Ngưỡng', '#fbbf24'],
      ]

  chart = new Chart(canvas.value, {
    type: 'line',
    data: {
      labels: [],
      datasets: datasets.map(([label, color], index) => ({
        label,
        borderColor: color,
        backgroundColor: color,
        borderWidth: 1.8,
        pointRadius: 0,
        spanGaps: false,
        borderDash: props.kind === 'ratio' && index === 2 ? [5, 4] : [],
      })),
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: {
        mode: 'index',
        intersect: false,
      },
      plugins: {
        legend: {
          labels: {
            color: '#b8c6d9',
          },
        },
      },
      scales: {
        x: {
          ticks: {
            color: '#9aadc5',
            maxTicksLimit: 6,
          },
          grid: {
            color: '#233449',
          },
        },
        y: {
          beginAtZero: true,
          ticks: {
            color: '#9aadc5',
          },
          grid: {
            color: '#233449',
          },
          title: {
            display: true,
            text: props.kind === 'rms' ? 'm/s²' : 'R',
            color: '#9aadc5',
          },
        },
      },
    },
  })

  updateChart()
}

onMounted(createChart)
watch(() => props.rows, updateChart)
onBeforeUnmount(() => chart?.destroy())
</script>

<template>
  <div class="chart-wrap">
    <canvas
      ref="canvas"
      role="img"
      :aria-label="kind === 'rms' ? 'Biểu đồ RMS' : 'Biểu đồ tỷ số truyền rung'"
    />
  </div>
</template>
