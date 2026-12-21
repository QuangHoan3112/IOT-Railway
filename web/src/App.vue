<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  Activity,
  AlertTriangle,
  Download,
  Maximize,
  Radio,
  Route,
  ShieldAlert,
  ShieldCheck,
  TrainTrack,
  WifiOff,
} from 'lucide-vue-next'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import LiveChart from './components/LiveChart.vue'
import DispatchPage from './components/DispatchPage.vue'

const statusInfo = {
  NORMAL: [
    'AN TOÀN THEO MẪU THỬ',
    'Mối nối phù hợp mẫu liên kết chặt.',
    'Tiếp tục giám sát.',
    'green',
  ],
  ABNORMAL: [
    'NGUY HIỂM',
    'Phát hiện dấu hiệu bất thường liên kết.',
    'Dừng thử nghiệm nếu cần và kiểm tra mối nối.',
    'red',
  ],
  NO_VIBRATION: [
    'CẦN LƯU Ý',
    'Chưa đủ tín hiệu rung để đánh giá.',
    'Kiểm tra nguồn tạo rung.',
    'amber',
  ],
  WARMING_UP: [
    'CẦN LƯU Ý',
    'Đang thu đủ dữ liệu rung hợp lệ.',
    'Duy trì nguồn rung ổn định.',
    'amber',
  ],
  SUSPECT: [
    'NGHI NGỜ BẤT THƯỜNG',
    'Tỷ số truyền rung thấp, đang xác nhận thời gian duy trì.',
    'Theo dõi mối nối.',
    'amber',
  ],
  UNCERTAIN: [
    'CHƯA THỂ ĐÁNH GIÁ',
    'Nguồn rung chưa đủ hoặc thời gian lấy mẫu không hợp lệ.',
    'Kiểm tra nguồn rung và chất lượng dữ liệu.',
    'amber',
  ],
  SENSOR_ERROR: [
    'CẦN LƯU Ý',
    'Lỗi đọc cảm biến.',
    'Kiểm tra nguồn và dây MPU6500.',
    'amber',
  ],
  CLIPPED: [
    'CẦN LƯU Ý',
    'Gia tốc vượt dải đo.',
    'Giảm rung và kiểm tra cấu hình đo.',
    'amber',
  ],
  OFFLINE: [
    'CẦN LƯU Ý',
    'Không nhận được mẫu mới.',
    'Kiểm tra ESP8266, Wi-Fi và backend.',
    'amber',
  ],
}

const sensorInfo = [
  ['sensor1_ok', 'S1 (0x68)'],
  ['sensor2_ok', 'S2 (0x69)'],
]

const page = ref(['#safety', '#dispatch'].includes(location.hash)
  ? location.hash.slice(1)
  : 'technical')
const snapshot = ref({ online: false, status: 'OFFLINE', sample: null })
const historyRows = ref([])
const events = ref([])
const backendError = ref('')
const installPrompt = ref(null)
const installHelp = ref('')
const isInstalled = ref(false)

let pollTimer
let stopped = false
let lastHistoryRequest = 0

const status = computed(() =>
  statusInfo[snapshot.value.status] ? snapshot.value.status : 'OFFLINE',
)
const statusMeta = computed(() => statusInfo[status.value])
const sample = computed(() =>
  snapshot.value.online ? snapshot.value.sample : null,
)
const alarmActive = computed(() => sample.value?.alarm_active === true)
const statusTone = computed(() => alarmActive.value ? 'red' : statusMeta.value[3])
const statusIcon = computed(() => {
  if (alarmActive.value) return ShieldAlert
  if (status.value === 'NORMAL') return ShieldCheck
  if (status.value === 'ABNORMAL') return ShieldAlert
  if (status.value === 'OFFLINE') return WifiOff
  return AlertTriangle
})
const faultSensors = computed(() =>
  sensorInfo
    .filter(([key]) => sample.value?.[key] === false)
    .map(([, label]) => label),
)
const qualityMessage = computed(() => {
  if (status.value !== 'SENSOR_ERROR') return statusMeta.value[1]
  if (faultSensors.value.length) {
    return `ESP8266 báo lỗi cảm biến: ${faultSensors.value.join(', ')}.`
  }
  return 'ESP8266 báo lỗi cảm biến nhưng chưa xác định được cảm biến.'
})
const statusMessage = computed(() => {
  const current = sample.value
  if (!alarmActive.value || !current) return qualityMessage.value
  if (current.signal_quality === 'VALID' && Number.isFinite(current.ratio) && Number.isFinite(current.exit_threshold)) {
    if (current.ratio >= current.exit_threshold) {
      return `R đã đạt ngưỡng phục hồi ${current.exit_threshold}. Đang xác nhận rung ổn định (${current.recovery_duration_ms ?? 0} ms). Cảnh báo đang giữ đến khi xác nhận xong.`
    }
    if (current.ratio >= current.threshold) {
      return `R nằm trong vùng giữ trạng thái (${current.threshold} đến dưới ${current.exit_threshold}). Cần R đạt ngưỡng phục hồi để tắt cảnh báo.`
    }
  }
  if (status.value === 'NO_VIBRATION') {
    return `Chưa đủ rung nguồn A1 (tối thiểu ${current.min_a1 ?? 0.3} m/s²) để xác nhận phục hồi. Cảnh báo trước đó vẫn đang giữ.`
  }
  return qualityMessage.value + (status.value !== 'ABNORMAL' ? ' Cảnh báo bất thường vẫn đang giữ.' : '')
})
const statusAction = computed(() => {
  if (status.value !== 'SENSOR_ERROR') return statusMeta.value[2]
  if (faultSensors.value.length) {
    return `Kiểm tra kết nối ${faultSensors.value.join(', ')} và nguồn khi đã tắt nguồn thiết bị.`
  }
  return 'Kiểm tra nguồn và dây kết nối cảm biến khi đã tắt nguồn thiết bị.'
})
const metricCards = computed(() => [
  {
    title: 'S1 · Nguồn rung',
    value: sample.value?.a1,
    unit: 'm/s²',
    color: 'blue',
  },
  {
    title: 'S2 · Nhận rung',
    value: sample.value?.a2,
    unit: 'm/s²',
    color: 'orange',
  },
  {
    title: 'Tỷ số truyền rung R',
    value: sample.value?.ratio,
    unit: 'A2 / A1',
    color: statusTone.value,
  },
  {
    title: sample.value?.algorithm_version ? 'R dùng xác nhận' : 'R sau lọc trung vị',
    value: sample.value?.filtered_ratio,
    unit: Number.isFinite(sample.value?.exit_threshold)
      ? `Báo: R < ${sample.value.threshold} · Phục hồi: R ≥ ${sample.value.exit_threshold}`
      : `Ngưỡng ${sample.value?.threshold ?? '—'}`,
    color: statusTone.value,
  },
])

function routeFromHash() {
  page.value = ['#safety', '#dispatch'].includes(location.hash)
    ? location.hash.slice(1)
    : 'technical'
}

function goToPage(target) {
  location.hash = target
  page.value = target
}

function formatNumber(value) {
  return Number.isFinite(value) ? value.toFixed(4) : '—'
}

function formatDate(value) {
  return value ? new Date(value).toLocaleString('vi-VN') : '—'
}

function sensorStatus(key) {
  if (sample.value?.[key] === true) return 'OK'
  if (sample.value?.[key] === false) return 'Lỗi'
  return 'Chưa rõ'
}

function sensorTone(key) {
  if (sample.value?.[key] === false) return 'amber'
  if (sample.value?.[key] === true) return 'green'
  return ''
}

async function getApi(resource) {
  const response = await fetch(`/api/${resource}`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(2200),
  })

  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return response.json()
}

async function poll() {
  try {
    snapshot.value = await getApi('current')
    backendError.value = ''
  } catch {
    snapshot.value = {
      ...snapshot.value,
      online: false,
      status: 'OFFLINE',
      sample: null,
    }
    backendError.value = 'Không kết nối được backend.'
  }

  if (Date.now() - lastHistoryRequest >= 1000) {
    lastHistoryRequest = Date.now()

    try {
      const [history, eventLog] = await Promise.all([
        getApi('history'),
        getApi('events'),
      ])
      historyRows.value = history
      events.value = eventLog
    } catch {
      // Keep the last successfully loaded history while the backend reconnects.
    }
  }

  if (!stopped) pollTimer = setTimeout(poll, sample.value?.firmware_version === 'V1' ? 150 : 350)
}

function toggleFullscreen() {
  if (document.fullscreenElement) {
    document.exitFullscreen?.()
    return
  }

  document.documentElement.requestFullscreen?.().catch(() => {})
}

function captureInstallPrompt(event) {
  event.preventDefault()
  installPrompt.value = event
  installHelp.value = ''
}

async function installApp() {
  installHelp.value = ''

  if (!installPrompt.value) {
    const isAppleMobile = /iphone|ipad|ipod/i.test(navigator.userAgent)
      || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)

    installHelp.value = isAppleMobile
      ? 'Trong Safari, nhấn Chia sẻ rồi chọn Thêm vào màn hình chính.'
      : 'Mở menu trình duyệt và chọn Cài đặt ứng dụng hoặc Thêm vào màn hình chính.'
    return
  }

  const promptEvent = installPrompt.value
  installPrompt.value = null
  await promptEvent.prompt()

  const result = await promptEvent.userChoice
  if (result.outcome === 'accepted') {
    installHelp.value = 'Đã bắt đầu cài Railway Monitor.'
  }
}

function markInstalled() {
  isInstalled.value = true
  installPrompt.value = null
  installHelp.value = ''
}

onMounted(() => {
  isInstalled.value = window.matchMedia('(display-mode: standalone)').matches
    || window.navigator.standalone === true

  window.addEventListener('hashchange', routeFromHash)
  window.addEventListener('beforeinstallprompt', captureInstallPrompt)
  window.addEventListener('appinstalled', markInstalled)
  poll()
})

onBeforeUnmount(() => {
  stopped = true
  clearTimeout(pollTimer)
  window.removeEventListener('hashchange', routeFromHash)
  window.removeEventListener('beforeinstallprompt', captureInstallPrompt)
  window.removeEventListener('appinstalled', markInstalled)
})
</script>

<template>
  <div class="shell">
    <header class="top">
      <div class="brand">
        <span class="brand-icon" aria-hidden="true">
          <TrainTrack :size="25" />
        </span>
        <div class="brand-copy">
          <h1>Railway Monitor</h1>
          <p>JOINT 01 · GIÁM SÁT LIÊN KẾT ĐƯỜNG RAY</p>
        </div>
      </div>

      <div class="header-actions">
        <Badge
          variant="outline"
          :class="snapshot.online ? 'green' : 'amber'"
          :aria-label="snapshot.online ? 'Thiết bị online' : 'Thiết bị offline'"
        >
          <Radio :size="14" aria-hidden="true" />
          <span class="device-label">
            {{ snapshot.online ? 'Thiết bị online' : 'Thiết bị offline' }}
          </span>
        </Badge>

        <Button
          v-if="!isInstalled"
          variant="outline"
          class="install-button"
          aria-label="Cài Railway Monitor"
          @click="installApp"
        >
          <Download :size="16" aria-hidden="true" />
          <span>Cài ứng dụng</span>
        </Button>
      </div>
    </header>

    <nav class="desktop-nav" aria-label="Điều hướng chính">
      <Button
        :variant="page === 'technical' ? 'default' : 'outline'"
        :aria-current="page === 'technical' ? 'page' : undefined"
        @click="goToPage('technical')"
      >
        <Activity aria-hidden="true" />
        Giám sát kỹ thuật
      </Button>
      <Button
        :variant="page === 'safety' ? 'default' : 'outline'"
        :aria-current="page === 'safety' ? 'page' : undefined"
        @click="goToPage('safety')"
      >
        <ShieldCheck aria-hidden="true" />
        Giám sát an toàn
      </Button>
      <Button
        :variant="page === 'dispatch' ? 'default' : 'outline'"
        :aria-current="page === 'dispatch' ? 'page' : undefined"
        @click="goToPage('dispatch')"
      >
        <Route aria-hidden="true" />
        Điều phối tuyến
      </Button>
      <Button variant="outline" class="fullscreen-button" @click="toggleFullscreen">
        <Maximize aria-hidden="true" />
        Toàn màn hình
      </Button>
    </nav>

    <nav class="mobile-tabbar" aria-label="Chọn màn hình giám sát">
      <button
        type="button"
        :class="{ active: page === 'technical' }"
        :aria-current="page === 'technical' ? 'page' : undefined"
        @click="goToPage('technical')"
      >
        <Activity :size="21" aria-hidden="true" />
        <span>Kỹ thuật</span>
      </button>
      <button
        type="button"
        :class="{ active: page === 'safety' }"
        :aria-current="page === 'safety' ? 'page' : undefined"
        @click="goToPage('safety')"
      >
        <ShieldCheck :size="21" aria-hidden="true" />
        <span>An toàn</span>
      </button>
      <button
        type="button"
        :class="{ active: page === 'dispatch' }"
        :aria-current="page === 'dispatch' ? 'page' : undefined"
        @click="goToPage('dispatch')"
      >
        <Route :size="21" aria-hidden="true" />
        <span>Điều phối</span>
      </button>
    </nav>

    <Alert v-if="installHelp" class="install-help" aria-live="polite">
      <AlertTitle>Cài Railway Monitor</AlertTitle>
      <AlertDescription>{{ installHelp }}</AlertDescription>
      <Button variant="outline" size="sm" @click="installHelp = ''">
        Đã hiểu
      </Button>
    </Alert>

    <Alert v-if="backendError" variant="destructive" class="backend-alert">
      <AlertTriangle aria-hidden="true" />
      <AlertTitle>Mất kết nối backend</AlertTitle>
      <AlertDescription>{{ backendError }}</AlertDescription>
    </Alert>

    <main v-if="page === 'safety'" class="safety-main">
      <Card :class="['safety-card', statusTone]" aria-live="polite">
        <CardContent class="safety-content">
          <div class="eyebrow">TRẠNG THÁI HIỆN TẠI · MỐI NỐI 01</div>
          <div class="halo">
            <component :is="statusIcon" :size="88" :stroke-width="1.4" />
          </div>
          <h2>{{ statusMeta[0] }}</h2>
          <p class="safety-desc">{{ statusMessage }}</p>

          <svg
            class="rail"
            viewBox="0 0 600 100"
            role="img"
            aria-label="Minh họa mối nối đường ray"
          >
            <g v-for="index in 12" :key="index">
              <rect :x="index * 46 - 10" y="15" width="18" height="70" rx="3" fill="#34465b" />
            </g>
            <g fill="#8294ab">
              <rect x="10" y="24" width="280" height="12" rx="3" />
              <rect x="310" y="24" width="280" height="12" rx="3" />
              <rect x="10" y="64" width="280" height="12" rx="3" />
              <rect x="310" y="64" width="280" height="12" rx="3" />
            </g>
            <g fill="currentColor">
              <rect x="272" y="20" width="56" height="20" rx="3" />
              <rect x="272" y="60" width="56" height="20" rx="3" />
            </g>
            <g fill="#142236">
              <circle
                v-for="(point, index) in [[281, 30], [319, 30], [281, 70], [319, 70]]"
                :key="index"
                :cx="point[0]"
                :cy="point[1]"
                r="4"
              />
            </g>
          </svg>

          <div class="action">
            <span>HÀNH ĐỘNG ĐỀ XUẤT</span>
            <strong>{{ statusAction }}</strong>
          </div>
          <small>Cập nhật cuối: {{ formatDate(snapshot.last_received) }}</small>
        </CardContent>
      </Card>
    </main>

    <DispatchPage v-else-if="page === 'dispatch'" :snapshot="snapshot" />

    <main v-else class="technical-main">
      <div class="section-head">
        <div>
          <h2>Giám sát thời gian thực</h2>
          <p>ESP8266 · 2 MPU6500 · dữ liệu từ thiết bị</p>
        </div>
        <Button variant="outline" as-child>
          <a href="/api/export.csv">
            <Download aria-hidden="true" />
            Xuất CSV
          </a>
        </Button>
      </div>

      <Alert :class="['status-alert', statusTone]" aria-live="polite">
        <component :is="statusIcon" aria-hidden="true" />
        <AlertTitle>{{ statusMeta[0] }} · {{ status }}</AlertTitle>
        <AlertDescription>{{ statusMessage }} {{ statusAction }}</AlertDescription>
      </Alert>

      <div class="metrics">
        <Card v-for="metric in metricCards" :key="metric.title">
          <CardHeader>
            <CardTitle class="metric-label">{{ metric.title }}</CardTitle>
          </CardHeader>
          <CardContent>
            <div :class="['metric-value', metric.color]">
              {{ formatNumber(metric.value) }}
            </div>
            <p class="muted">{{ metric.unit }}</p>
          </CardContent>
        </Card>
      </div>

      <div class="charts">
        <Card>
          <CardHeader>
            <CardTitle>Gia tốc RMS</CardTitle>
          </CardHeader>
          <CardContent>
            <LiveChart :rows="historyRows" kind="rms" />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Tỷ số truyền rung</CardTitle>
          </CardHeader>
          <CardContent>
            <LiveChart :rows="historyRows" kind="ratio" />
          </CardContent>
        </Card>
      </div>

      <div class="details">
        <Card>
          <CardHeader>
            <CardTitle>Thiết bị & chất lượng đo</CardTitle>
          </CardHeader>
          <CardContent class="kv">
            <div>
              <span>S1 (0x68)</span>
              <strong :class="sensorTone('sensor1_ok')">
                {{ sensorStatus('sensor1_ok') }}
              </strong>
            </div>
            <div>
              <span>S2 (0x69)</span>
              <strong :class="sensorTone('sensor2_ok')">
                {{ sensorStatus('sensor2_ok') }}
              </strong>
            </div>
            <div><span>Sequence</span><strong>{{ sample?.sequence ?? '—' }}</strong></div>
            <div><span>Cửa sổ (ms)</span><strong>{{ sample?.window_ms ?? '—' }}</strong></div>
            <div><span>Overruns</span><strong>{{ sample?.overruns ?? '—' }}</strong></div>
            <template v-if="sample?.algorithm_version">
              <div><span>Chất lượng tín hiệu</span><strong>{{ sample.signal_quality ?? '—' }}</strong></div>
              <div><span>Ngưỡng kích hoạt</span><strong>{{ formatNumber(sample.threshold) }}</strong></div>
              <div><span>Ngưỡng phục hồi</span><strong>{{ formatNumber(sample.exit_threshold) }}</strong></div>
              <div><span>Duy trì bất thường (ms)</span><strong>{{ sample.abnormal_duration_ms ?? '—' }}</strong></div>
              <div><span>Duy trì phục hồi (ms)</span><strong>{{ sample.recovery_duration_ms ?? '—' }}</strong></div>
              <div><span>Cảnh báo đang giữ</span><strong :class="alarmActive ? 'red' : 'green'">{{ alarmActive ? 'Có' : 'Không' }}</strong></div>
            </template>
            <div v-else><span>Mẫu bộ lọc</span><strong>{{ sample?.filter_count ?? 0 }}/5</strong></div>
            <div>
              <span>Mẫu bỏ lỡ (phiên backend)</span>
              <strong>{{ snapshot.missed_samples ?? 0 }}</strong>
            </div>
            <div>
              <span>Cập nhật cuối</span>
              <strong>{{ formatDate(snapshot.last_received) }}</strong>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Nhật ký chuyển trạng thái</CardTitle>
          </CardHeader>
          <CardContent>
            <div v-if="!events.length" class="muted">Chưa có sự kiện.</div>
            <div class="event-list">
              <div v-for="event in events.slice(0, 20)" :key="event.id" class="event">
                <Badge variant="outline" :class="statusInfo[event.status]?.[3]">
                  {{ event.status }}
                </Badge>
                <span>
                  {{ event.detail || statusInfo[event.status]?.[1] || event.status }}
                </span>
                <small>{{ formatDate(event.time) }}</small>
              </div>
            </div>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Lịch sử đo gần nhất</CardTitle>
        </CardHeader>
        <CardContent>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Thời gian</th>
                  <th>Seq</th>
                  <th>A1</th>
                  <th>A2</th>
                  <th>R</th>
                  <th>R lọc</th>
                  <th>Trạng thái</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in [...historyRows].reverse().slice(0, 30)"
                  :key="`${row.boot_id}:${row.sequence}`"
                >
                  <td>{{ formatDate(row.received_at) }}</td>
                  <td>{{ row.sequence }}</td>
                  <td>{{ formatNumber(row.a1) }}</td>
                  <td>{{ formatNumber(row.a2) }}</td>
                  <td>{{ formatNumber(row.ratio) }}</td>
                  <td>{{ formatNumber(row.filtered_ratio) }}</td>
                  <td :class="statusInfo[row.status]?.[3]">{{ row.status }}</td>
                </tr>
                <tr v-if="!historyRows.length">
                  <td colspan="7">Chưa có dữ liệu từ ESP8266.</td>
                </tr>
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>
    </main>

    <footer>
      Mô hình thử nghiệm Nhóm 3 · Không dùng làm chứng nhận an toàn đường sắt thực tế.
    </footer>
  </div>
</template>
