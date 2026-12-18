<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

const state = ref(null)
const error = ref('')
const busy = ref(false)
const mapViewport = ref(null)
const mapZoom = ref(1)
const mapOffset = ref({ x: 0, y: 0 })
const mapPanning = ref(false)
const selectedScenario = ref('fault-ahead')
const selectedSection = ref('BS_TH')
const incidentType = ref('section_closure')
const faultDuration = ref('120')
const selectedTrainId = ref('SE5')

const scenarios = [
  { id: 'fault-ahead', label: 'Lỗi phía trước · có đường tránh' },
  { id: 'no-bypass', label: 'Lỗi tuyến · không có đường tránh' },
  { id: 'occupied-section', label: 'Lỗi trên đoạn đang có tàu' },
  { id: 'single-track-meet', label: 'Xung đột hai chiều trên đoạn đơn' },
]

let pollTimer
let stopped = false

const stations = computed(() => state.value?.network?.stations ?? [])
const stationById = computed(() => Object.fromEntries(stations.value.map((station) => [station.id, station])))
const trains = computed(() => state.value?.trains ?? [])
const incidents = computed(() => state.value?.incidents ?? [])
const activeIncidents = computed(() => incidents.value.filter((incident) => incident.status === 'active'))
const latestProposal = computed(() => [...(state.value?.proposals ?? [])].reverse().find((item) => item.status === 'pending')
  ?? [...(state.value?.proposals ?? [])].at(-1)
  ?? null)
const focusedTrain = computed(() => trains.value.find((train) => train.id === selectedTrainId.value) ?? trains.value[0] ?? null)
const proposalSegments = computed(() => new Set(
  latestProposal.value?.plans?.flatMap((plan) => plan.segment_ids ?? []) ?? [],
))
const runningCount = computed(() => state.value?.stats?.moving_count ?? 0)
const sensorTone = computed(() => {
  const sensor = state.value?.sensor
  if (!sensor?.online) return 'muted'
  if (['ABNORMAL', 'SENSOR_ERROR', 'CLIPPED'].includes(sensor.status)) return 'danger'
  return sensor.status === 'NORMAL' ? 'ok' : 'warn'
})
const sourceLabel = computed(() => state.value?.data_source ?? 'Dữ liệu lịch mẫu')
const mapTransform = computed(() => `translate(${mapOffset.value.x}px, ${mapOffset.value.y}px) scale(${mapZoom.value})`)
const mapZoomLabel = computed(() => `${Math.round(mapZoom.value * 100)}%`)

const trainMarkers = computed(() => {
  const labels = []
  const occupied = stations.value.map((station) => {
    const width = Math.max(48, station.name.length * 6.4)
    const top = station.y < 150 ? station.y - 31 : station.y + 20
    return { left: station.x - width / 2, right: station.x + width / 2, top, bottom: top + 39 }
  })
  const labelOffsets = [
    [0, -34], [0, 34], [104, -20], [-104, -20],
    [104, 20], [-104, 20], [0, -68], [0, 68],
    [0, -102], [0, 102], [160, -34], [-160, -34],
    [160, 34], [-160, 34], [160, -72], [-160, -72],
    [160, 72], [-160, 72],
  ]

  for (const train of trains.value) {
    const point = trainPosition(train)
    const width = Math.max(56, Math.min(104, train.name.length * 6.5 + 18))
    let labelX = point.x
    let labelY = point.y - 34
    let box = null

    for (const [offsetX, offsetY] of labelOffsets) {
      const x = point.x + offsetX
      const y = point.y + offsetY
      const candidate = { left: x - width / 2, right: x + width / 2, top: y - 13, bottom: y + 13 }
      const inBounds = candidate.left >= 16 && candidate.right <= 1072
        && candidate.top >= 14 && candidate.bottom <= 526
      const collides = occupied.some((rect) => candidate.left < rect.right + 7
        && candidate.right + 7 > rect.left
        && candidate.top < rect.bottom + 5
        && candidate.bottom + 5 > rect.top)

      if (inBounds && !collides) {
        labelX = x
        labelY = y
        box = candidate
        break
      }
    }

    if (!box) box = { left: labelX - width / 2, right: labelX + width / 2, top: labelY - 13, bottom: labelY + 13 }
    occupied.push(box)
    labels.push({ ...train, ...point, labelX, labelY, labelWidth: width })
  }

  return labels
})

async function api(path, options = {}) {
  const response = await fetch(path, {
    cache: 'no-store',
    signal: AbortSignal.timeout(3000),
    ...options,
    headers: { 'Content-Type': 'application/json', ...(options.headers ?? {}) },
  })
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    if (response.status === 404 && path.startsWith('/api/dispatch/')) {
      throw new Error('Backend đang chạy phiên bản cũ hoặc sai thư mục. Hãy dừng tiến trình bằng Ctrl+C rồi chạy lại backend/server.py trong dự án này.')
    }
    throw new Error(body.error || `HTTP ${response.status}`)
  }
  return body
}

function setStateFromResponse(body) {
  state.value = body.state ?? body
}

async function poll() {
  try {
    state.value = await api('/api/dispatch/state')
    error.value = ''
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : 'Không tải được trạng thái điều độ.'
  }
  if (!stopped) pollTimer = window.setTimeout(poll, error.value ? 5000 : 500)
}

async function perform(path, payload) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const body = await api(path, {
      method: 'POST',
      body: JSON.stringify(payload ?? {}),
    })
    setStateFromResponse(body)
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : 'Thao tác không thành công.'
  } finally {
    busy.value = false
  }
}

function resetDemo() {
  perform('/api/dispatch/demo/reset', { scenario_id: selectedScenario.value })
}

function control(action, speed) {
  perform('/api/dispatch/demo/control', { action, ...(speed ? { speed } : {}) })
}

function injectFault() {
  perform('/api/dispatch/incidents', {
    section_id: selectedSection.value,
    type: incidentType.value,
    source: 'manual',
    duration_min: faultDuration.value === 'indefinite' ? null : Number(faultDuration.value),
  })
}

function decide(proposalId, decision) {
  perform(`/api/dispatch/proposals/${encodeURIComponent(proposalId)}/decision`, { decision })
}

function resolveIncident(incidentId) {
  perform(`/api/dispatch/incidents/${encodeURIComponent(incidentId)}/resolve`, {})
}

function stationName(id) {
  return stationById.value[id]?.name ?? id
}

function formatMinutes(value) {
  if (value === null || value === undefined || !Number.isFinite(value)) return 'Chưa xác định'
  return `${Math.round(value)} phút`
}

function formatDelay(value) {
  if (value === null || value === undefined || !Number.isFinite(value)) return 'Đang chờ phương án'
  if (value <= 0) return 'Đúng giờ mẫu'
  return `+${Math.round(value)} phút`
}

function trainPosition(train) {
  const segment = state.value?.network?.segments?.find((item) => item.id === train.segment_id)
  let x
  let y
  if (segment && train.progress !== null && train.progress !== undefined) {
    const from = stationById.value[train.from]
    const to = stationById.value[train.to]
    if (!from || !to) return { x: 0, y: 0 }
    x = from.x + (to.x - from.x) * train.progress
    y = from.y + (to.y - from.y) * train.progress
  } else {
    const station = stationById.value[train.station_id]
    if (!station) return { x: 0, y: 0 }
    x = station.x
    y = station.y
  }
  return { x, y }
}

function chooseSection(sectionId) {
  if (suppressMapClick) return
  selectedSection.value = sectionId
}

function zoomMap(nextZoom, clientX, clientY) {
  if (!mapViewport.value) return
  const rect = mapViewport.value.getBoundingClientRect()
  const anchorX = clientX === undefined ? rect.width / 2 : clientX - rect.left
  const anchorY = clientY === undefined ? rect.height / 2 : clientY - rect.top
  const next = Math.max(0.2, Math.min(2.5, nextZoom))
  const factor = next / mapZoom.value
  mapOffset.value = {
    x: anchorX - (anchorX - mapOffset.value.x) * factor,
    y: anchorY - (anchorY - mapOffset.value.y) * factor,
  }
  mapZoom.value = next
}

function changeMapZoom(direction) {
  zoomMap(mapZoom.value * (direction > 0 ? 1.15 : 1 / 1.15))
}

function zoomMapWithWheel(event) {
  zoomMap(mapZoom.value * (event.deltaY < 0 ? 1.1 : 1 / 1.1), event.clientX, event.clientY)
}

function resetMapView() {
  fitMap()
}

function fitMap() {
  if (!mapViewport.value) return
  const width = Math.max(mapViewport.value.clientWidth, 1360)
  const height = width * (540 / 1088)
  const scale = Math.max(0.2, Math.min(1, mapViewport.value.clientWidth / width, mapViewport.value.clientHeight / height))
  mapZoom.value = scale
  mapOffset.value = {
    x: (mapViewport.value.clientWidth - width * scale) / 2,
    y: (mapViewport.value.clientHeight - height * scale) / 2,
  }
}

let panSession = null
let suppressMapClick = false

function startMapPan(event) {
  if (event.button !== 0 || event.target.closest('.map-controls')) return
  panSession = {
    pointerId: event.pointerId,
    clientX: event.clientX,
    clientY: event.clientY,
    offsetX: mapOffset.value.x,
    offsetY: mapOffset.value.y,
    moved: false,
  }
  mapPanning.value = true
  window.addEventListener('pointermove', moveMapPan)
  window.addEventListener('pointerup', stopMapPan)
  window.addEventListener('pointercancel', stopMapPan)
}

function moveMapPan(event) {
  if (!panSession || event.pointerId !== panSession.pointerId) return
  const deltaX = event.clientX - panSession.clientX
  const deltaY = event.clientY - panSession.clientY
  if (Math.abs(deltaX) + Math.abs(deltaY) > 3) panSession.moved = true
  if (panSession.moved) {
    mapOffset.value = { x: panSession.offsetX + deltaX, y: panSession.offsetY + deltaY }
  }
}

function stopMapPan(event) {
  if (!panSession || (event?.pointerId !== undefined && event.pointerId !== panSession.pointerId)) return
  suppressMapClick = panSession.moved
  panSession = null
  mapPanning.value = false
  window.removeEventListener('pointermove', moveMapPan)
  window.removeEventListener('pointerup', stopMapPan)
  window.removeEventListener('pointercancel', stopMapPan)
  if (suppressMapClick) window.setTimeout(() => { suppressMapClick = false }, 0)
}

onMounted(() => {
  stopped = false
  fitMap()
  poll()
})

onBeforeUnmount(() => {
  stopped = true
  window.clearTimeout(pollTimer)
  window.removeEventListener('pointermove', moveMapPan)
  window.removeEventListener('pointerup', stopMapPan)
  window.removeEventListener('pointercancel', stopMapPan)
})
</script>

<template>
  <main class="dispatch-workspace">
    <header class="dispatch-topline">
      <div>
        <p class="dispatch-kicker">MÔ PHỎNG ĐIỀU ĐỘ · VIỆT NAM</p>
        <h2>Hà Nội <span>—</span> Vinh</h2>
        <p class="dispatch-subtitle">Theo dõi tàu, phát hiện xung đột và duyệt phương án khi có sự cố.</p>
      </div>
      <div class="dispatch-statuses">
        <span class="state-chip" :class="state?.running ? 'ok' : 'muted'">
          <i class="status-dot" />{{ state?.running ? 'Đồng hồ đang chạy' : 'Đồng hồ tạm dừng' }}
        </span>
        <span class="state-chip" :class="sensorTone">
          <i class="status-dot" />ESP {{ state?.sensor?.online ? state.sensor.status : 'offline · dùng mô phỏng' }}
        </span>
      </div>
    </header>

    <div v-if="error" class="dispatch-error" role="alert">{{ error }}</div>

    <section class="dispatch-toolbar" aria-label="Điều khiển mô phỏng">
      <label class="toolbar-select">
        <span>Kịch bản</span>
        <select v-model="selectedScenario" @change="resetDemo">
          <option v-for="scenario in scenarios" :key="scenario.id" :value="scenario.id">
            {{ scenario.label }}
          </option>
        </select>
      </label>
      <div class="clock-controls">
        <button type="button" class="primary-control" :disabled="busy || state?.running" @click="control('start', state?.speed ?? 30)">
          Chạy mô phỏng
        </button>
        <button type="button" :disabled="busy || !state?.running" @click="control('pause')">Tạm dừng</button>
        <button type="button" :disabled="busy || state?.running" @click="control('step')">+1 phút</button>
        <label class="speed-control">
          <span>Tốc độ</span>
          <select :value="state?.speed ?? 30" @change="control(state?.running ? 'start' : 'pause', Number($event.target.value))">
            <option :value="1">1×</option>
            <option :value="10">10×</option>
            <option :value="30">30×</option>
            <option :value="60">60×</option>
          </select>
        </label>
        <button type="button" class="reset-control" :disabled="busy" @click="resetDemo">Đặt lại</button>
      </div>
      <div class="sim-clock">
        <span>GIỜ MÔ PHỎNG</span>
        <strong>{{ state?.sim_time ?? '—' }}</strong>
      </div>
    </section>

    <section class="dispatch-metrics" aria-label="Tóm tắt lưu thông">
      <div><span>Tàu đang chạy</span><strong>{{ String(runningCount).padStart(2, '0') }}<small> / {{ state?.stats?.train_count ?? 0 }}</small></strong></div>
      <div><span>Đoạn ray đóng</span><strong class="metric-danger">{{ String(state?.stats?.blocked_count ?? 0).padStart(2, '0') }}</strong></div>
      <div><span>Tàu bị ảnh hưởng</span><strong>{{ String(state?.stats?.affected_count ?? 0).padStart(2, '0') }}</strong></div>
      <div><span>Tổng trễ trọng số</span><strong>{{ formatMinutes(state?.stats?.weighted_delay_min) }}</strong></div>
    </section>

    <div class="dispatch-grid">
      <section class="network-panel" aria-labelledby="network-title">
        <div class="panel-heading">
          <div>
            <p class="panel-kicker">SƠ ĐỒ TUYẾN</p>
            <h3 id="network-title">{{ state?.network?.name ?? 'Mạng lưới mô phỏng' }}</h3>
          </div>
          <div class="legend" aria-label="Chú giải">
            <span><i class="legend-line normal" />Thông tuyến</span>
            <span><i class="legend-line proposed" />Phương án</span>
            <span><i class="legend-line closed" />Đang khóa</span>
            <span><i class="legend-line slow" />Hạn chế tốc độ</span>
            <span><i class="legend-line demo" />Đoạn mô phỏng</span>
          </div>
        </div>

        <div class="map-toolbar">
          <div class="map-controls" aria-label="Điều khiển sơ đồ">
            <button type="button" aria-label="Thu nhỏ sơ đồ" @click="changeMapZoom(-1)">−</button>
            <output aria-live="polite">{{ mapZoomLabel }}</output>
            <button type="button" aria-label="Phóng to sơ đồ" @click="changeMapZoom(1)">+</button>
            <button type="button" class="map-reset" @click="resetMapView">Vừa khung</button>
          </div>
          <span class="map-hint">Lăn chuột để phóng/thu · giữ chuột kéo sơ đồ</span>
        </div>

        <div
          ref="mapViewport"
          class="network-viewport"
          :class="{ panning: mapPanning }"
          aria-label="Vùng sơ đồ có thể phóng to và kéo"
          @pointerdown="startMapPan"
          @wheel.prevent="zoomMapWithWheel"
        >
          <div class="network-stage" :style="{ transform: mapTransform }">
          <svg class="network-svg" viewBox="0 0 1088 540" role="img" aria-label="Sơ đồ ga Hà Nội đến Vinh, tàu và đoạn ray">
            <g v-for="segment in state?.network?.segments ?? []" :key="segment.id">
              <line
                :x1="stationById[segment.from]?.x" :y1="stationById[segment.from]?.y"
                :x2="stationById[segment.to]?.x" :y2="stationById[segment.to]?.y"
                :class="['track-line', {
                  blocked: segment.status === 'blocked',
                  slow: segment.status === 'slow',
                  recovery: segment.status === 'recovery_pending',
                  synthetic: segment.synthetic,
                  proposed: proposalSegments.has(segment.id),
                  occupied: segment.occupants?.length,
                  chosen: selectedSection === segment.id,
                }]"
              />
              <line
                :x1="stationById[segment.from]?.x" :y1="stationById[segment.from]?.y"
                :x2="stationById[segment.to]?.x" :y2="stationById[segment.to]?.y"
                class="track-hit"
                tabindex="0" role="button"
                :aria-label="`Chọn đoạn ${stationName(segment.from)} đến ${stationName(segment.to)}`"
                @click="chooseSection(segment.id)"
                @keydown.enter.prevent="chooseSection(segment.id)"
                @keydown.space.prevent="chooseSection(segment.id)"
              />
              <text
                class="segment-label"
                :x="(stationById[segment.from]?.x + stationById[segment.to]?.x) / 2"
                :y="(stationById[segment.from]?.y + stationById[segment.to]?.y) / 2 - 10"
                text-anchor="middle"
              >{{ segment.length_km }} km</text>
            </g>

            <g v-for="station in stations" :key="station.id" class="station-node">
              <circle :cx="station.x" :cy="station.y" :r="station.synthetic ? 9 : 13" :class="{ synthetic: station.synthetic }" />
              <text :x="station.x" :y="station.y + (station.y < 150 ? -18 : 32)" text-anchor="middle" class="station-label">
                {{ station.synthetic ? station.name.replace(' · mô phỏng', '') : station.name }}
              </text>
              <text :x="station.x" :y="station.y + (station.y < 150 ? -4 : 48)" text-anchor="middle" class="station-km">
                {{ station.km === null ? 'ĐIỂM GIẢ LẬP' : `${station.km} km` }}
              </text>
            </g>

            <g v-for="train in trainMarkers" :key="train.id" class="train-marker" :class="[`kind-${train.kind}`, { focused: train.id === selectedTrainId }]">
              <line :x1="train.x" :y1="train.y" :x2="train.labelX" :y2="train.labelY" class="train-leader" />
              <circle :cx="train.x" :cy="train.y" r="6" class="train-dot" />
              <circle v-if="train.id === selectedTrainId" :cx="train.x" :cy="train.y" r="12" class="train-focus-ring" />
              <g :transform="`translate(${train.labelX}, ${train.labelY})`">
                <rect :x="-train.labelWidth / 2" y="-13" :width="train.labelWidth" height="26" rx="7" class="train-pill" />
                <text y="4" text-anchor="middle" class="train-label">{{ train.name }}</text>
                <title>{{ train.name }} · {{ train.state }} · {{ train.eta ?? 'đang chờ' }}</title>
              </g>
            </g>
          </svg>
          </div>
        </div>
        <div class="network-caption">
          <span>{{ state?.scenario?.description }}</span>
          <span>{{ sourceLabel }}</span>
        </div>
      </section>

      <aside class="dispatch-inspector">
        <section class="inspector-section incident-section" aria-labelledby="incident-title">
          <div class="section-title-row">
            <div>
              <p class="panel-kicker">SỰ CỐ</p>
              <h3 id="incident-title">Bảo vệ đoạn ray</h3>
            </div>
            <span class="incident-count">{{ activeIncidents.length }} đang mở</span>
          </div>
          <div class="fault-form">
            <label>
              <span>Loại sự cố</span>
              <select v-model="incidentType">
                <option value="section_closure">Đoạn ray bị khóa</option>
                <option value="signal_failure">Lỗi tín hiệu · khóa đoạn</option>
                <option value="speed_restriction">Hạn chế tốc độ</option>
              </select>
            </label>
            <label>
              <span>Đoạn ray</span>
              <select v-model="selectedSection">
                <option v-for="segment in state?.network?.segments ?? []" :key="segment.id" :value="segment.id">
                  {{ stationName(segment.from) }} – {{ stationName(segment.to) }}{{ segment.synthetic ? ' · mô phỏng' : '' }}
                </option>
              </select>
            </label>
            <label>
              <span>Thời gian khóa</span>
              <select v-model="faultDuration">
                <option value="30">30 phút</option>
                <option value="60">60 phút</option>
                <option value="120">120 phút</option>
                <option value="indefinite">Chưa rõ</option>
              </select>
            </label>
            <button type="button" class="fault-button" :disabled="busy" @click="injectFault">Phát lỗi mô phỏng</button>
          </div>
          <div class="sensor-readout" :class="sensorTone">
            <span class="sensor-indicator"><i class="status-dot" />{{ state?.sensor?.online ? `ESP · ${state.sensor.status}` : 'Không có ESP · lỗi thủ công' }}</span>
            <small>{{ state?.sensor?.message ?? 'Đang tải trạng thái cảm biến…' }}</small>
          </div>
          <div v-if="activeIncidents.length" class="incident-list">
            <article v-for="incident in activeIncidents" :key="incident.id" class="incident-row">
              <div>
                <strong>{{ incident.id }} · {{ incident.section_id }}</strong>
                <span>{{ incident.type === 'speed_restriction' ? 'Hạn chế tốc độ · ' : '' }}{{ incident.detail }}</span>
              </div>
              <button
                type="button" class="text-button"
                :disabled="busy || (incident.source === 'esp' && !incident.clear_ready)"
                :title="incident.source === 'esp' && !incident.clear_ready ? 'Cần 5 mẫu NORMAL liên tiếp' : 'Xác nhận đoạn ray đã phục hồi'"
                @click="resolveIncident(incident.id)"
              >Xác nhận phục hồi</button>
            </article>
          </div>
        </section>

        <section class="inspector-section proposal-section" aria-labelledby="proposal-title">
          <div class="section-title-row">
            <div>
              <p class="panel-kicker">ĐỀ XUẤT ĐIỀU ĐỘ</p>
              <h3 id="proposal-title">{{ latestProposal ? latestProposal.id : 'Chưa có phương án' }}</h3>
            </div>
            <span v-if="latestProposal" class="proposal-state" :class="latestProposal.status">{{ latestProposal.status }}</span>
          </div>
          <template v-if="latestProposal">
            <p class="proposal-note">{{ latestProposal.note }} Thứ tự xét: {{ latestProposal.order_name }}.</p>
            <div class="proposal-plans">
              <article v-for="plan in latestProposal.plans" :key="plan.train_id" class="plan-row" :class="{ selected: plan.train_id === selectedTrainId }">
                <div class="plan-row-head">
                  <strong>{{ plan.train_id }}</strong>
                  <span>{{ plan.action === 'reroute' ? 'Đổi tuyến' : plan.action === 'retime' ? 'Đổi giờ' : 'Chờ an toàn' }}</span>
                </div>
                <p>{{ plan.station_ids.map(stationName).join(' → ') || 'Giữ tại ga an toàn' }}</p>
                <div class="plan-impact">
                  <span>Đến {{ plan.eta ?? 'chưa xác định' }}</span>
                  <span>{{ formatDelay(plan.delay_min) }}</span>
                  <span v-if="plan.extra_km">+{{ plan.extra_km }} km</span>
                </div>
                <small>{{ plan.reason }}</small>
              </article>
            </div>
            <div v-if="latestProposal.status === 'pending'" class="proposal-actions">
              <button type="button" class="primary-control" :disabled="busy" @click="decide(latestProposal.id, 'apply')">Áp dụng trong mô phỏng</button>
              <button type="button" :disabled="busy" @click="decide(latestProposal.id, 'reject')">Từ chối</button>
            </div>
            <div class="score-line">
              <span>Điểm mục tiêu theo thứ tự: {{ latestProposal.score?.join(' · ') }}</span>
              <span>Chỉ số demo · thấp hơn tốt hơn</span>
            </div>
          </template>
          <p v-else class="empty-state">Phát một lỗi mô phỏng hoặc kết nối ESP có cảnh báo rung để tạo phương án.</p>
        </section>
      </aside>
    </div>

    <section class="timetable-panel" aria-labelledby="timetable-title">
      <div class="section-title-row timetable-heading">
        <div>
          <p class="panel-kicker">LỊCH VÀ VỊ TRÍ</p>
          <h3 id="timetable-title">Tàu trong vùng điều độ</h3>
        </div>
        <label class="train-filter">
          <span>Chọn tàu để theo dõi</span>
          <select v-model="selectedTrainId">
            <option v-for="train in trains" :key="train.id" :value="train.id">{{ train.name }}</option>
          </select>
        </label>
      </div>
      <div class="table-scroll">
        <table>
          <thead>
            <tr><th>Tàu</th><th>Loại</th><th>Vị trí hiện tại</th><th>Giờ đến dự kiến</th><th>Trễ</th><th>Trạng thái</th></tr>
          </thead>
          <tbody>
            <tr v-for="train in trains" :key="train.id" :class="{ 'row-focused': train.id === selectedTrainId }" @click="selectedTrainId = train.id">
              <td><strong>{{ train.name }}</strong><small v-if="train.source === 'synthetic'">Mô phỏng</small></td>
              <td>{{ train.kind === 'express' ? 'Khách nhanh' : train.kind === 'local' ? 'Địa phương' : 'Hàng' }}</td>
              <td>{{ train.segment_id ? `${stationName(train.from)} → ${stationName(train.to)}` : stationName(train.station_id) }}</td>
              <td>{{ train.eta ?? 'Chờ mở tuyến' }}</td>
              <td :class="{ 'delay-value': train.delay_min > 0 }">{{ formatDelay(train.delay_min) }}</td>
              <td><span class="train-state" :class="train.state">{{ train.state === 'moving' ? 'Đang chạy' : train.state === 'scheduled' ? 'Theo lịch' : train.state === 'waiting' ? 'Đang chờ' : train.state === 'emergency_hold' ? 'Giữ tại đoạn lỗi' : train.state === 'held' ? 'Giữ tại ga' : 'Đã đến' }}</span></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="event-strip" aria-labelledby="event-title">
      <div class="event-heading">
        <p class="panel-kicker">NHẬT KÝ MÔ PHỎNG</p>
        <h3 id="event-title">Quyết định và sự kiện</h3>
      </div>
      <ol>
        <li v-for="event in state?.events ?? []" :key="event.id">
          <time>{{ event.time }}</time><span>{{ event.message }}</span>
        </li>
      </ol>
    </section>

    <footer class="dispatch-footnote">
      <span>Chế độ mô phỏng · không điều khiển tàu, tín hiệu hoặc thiết bị khóa liên động.</span>
      <span>Đường tránh và năng lực ga là giả định demo. {{ sourceLabel }}</span>
    </footer>
  </main>
</template>

<style scoped>
.dispatch-workspace {
  --surface: #111d2e;
  --surface-raised: #17263a;
  --line: #2b3b51;
  --text-soft: #9aadc5;
  display: grid;
  gap: 18px;
  min-width: 0;
  color: #e6edf7;
}

.dispatch-topline,
.dispatch-statuses,
.dispatch-toolbar,
.clock-controls,
.panel-heading,
.section-title-row,
.network-caption,
.plan-row-head,
.plan-impact,
.proposal-actions,
.score-line,
.dispatch-footnote {
  display: flex;
  align-items: center;
}

.dispatch-topline,
.dispatch-toolbar,
.panel-heading,
.section-title-row,
.network-caption,
.score-line,
.dispatch-footnote {
  justify-content: space-between;
}

.dispatch-topline { gap: 20px; padding: 2px 0 4px; }
.dispatch-topline h2 { margin: 0; font-size: clamp(23px, 3vw, 32px); letter-spacing: -0.04em; }
.dispatch-topline h2 span { color: #6686a8; font-weight: 400; }
.dispatch-kicker, .panel-kicker { margin: 0 0 6px; color: #81a2c4; font-size: 10px; font-weight: 700; letter-spacing: .12em; }
.dispatch-subtitle { margin: 5px 0 0; color: var(--text-soft); font-size: 12px; }
.dispatch-statuses { gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.state-chip, .incident-count, .proposal-state, .train-state { display: inline-flex; align-items: center; gap: 7px; border-radius: 999px; padding: 6px 9px; background: #1c2b40; color: #c7d4e4; font-size: 10px; white-space: nowrap; }
.status-dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
.ok { color: #68d7ad !important; }
.warn { color: #f3c46e !important; }
.danger { color: #ff8181 !important; }
.muted { color: #9aadc5 !important; }
.dispatch-error { border-left: 3px solid #ff8181; padding: 9px 12px; background: #351e2a; color: #ffc1c1; font-size: 12px; }

.dispatch-toolbar { gap: 16px; min-height: 68px; padding: 12px 14px; border: 1px solid var(--line); border-radius: 10px; background: #111d2e; }
.toolbar-select, .speed-control, .fault-form label, .train-filter { display: grid; gap: 5px; color: var(--text-soft); font-size: 10px; }
.toolbar-select { min-width: 205px; }
.dispatch-workspace select { height: 33px; min-width: 0; border: 1px solid #354961; border-radius: 6px; background: var(--surface); color: #e6edf7; padding: 0 9px; font: inherit; font-size: 11px; }
.clock-controls { gap: 7px; flex-wrap: wrap; }
.dispatch-workspace button { min-height: 34px; border: 1px solid #384c65; border-radius: 6px; background: #1a2a40; color: #dce6f2; padding: 0 11px; font: inherit; font-size: 11px; cursor: pointer; transition: background .16s ease, border-color .16s ease, transform .16s ease; }
.dispatch-workspace button:hover:not(:disabled) { border-color: #7196bc; background: #223852; }
.dispatch-workspace button:active:not(:disabled) { transform: translateY(1px); }
.dispatch-workspace button:disabled { opacity: .48; cursor: not-allowed; }
.dispatch-workspace .primary-control { border-color: #286c68; background: #15534f; color: #d9fff4; }
.dispatch-workspace .primary-control:hover:not(:disabled) { background: #1a6b63; }
.dispatch-workspace .reset-control { margin-left: 2px; }
.speed-control select { width: 66px; }
.sim-clock { display: grid; justify-items: end; gap: 2px; flex: 0 0 auto; }
.sim-clock span { color: #8196ae; font-size: 9px; letter-spacing: .1em; }
.sim-clock strong { font-size: 21px; font-variant-numeric: tabular-nums; }

.dispatch-metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); border-bottom: 1px solid var(--line); }
.dispatch-metrics > div { display: grid; gap: 5px; padding: 7px 14px 11px; border-right: 1px solid var(--line); }
.dispatch-metrics > div:first-child { padding-left: 0; }
.dispatch-metrics > div:last-child { border-right: 0; }
.dispatch-metrics span { color: var(--text-soft); font-size: 10px; }
.dispatch-metrics strong { font-size: 18px; font-variant-numeric: tabular-nums; }
.dispatch-metrics strong small { color: #8ca0b8; font-size: 11px; font-weight: 500; }
.metric-danger { color: #ff8181; }

.dispatch-grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; align-items: start; }
.network-panel, .inspector-section, .timetable-panel, .event-strip { min-width: 0; border: 1px solid var(--line); border-radius: 11px; background: var(--surface); }
.panel-heading { gap: 16px; padding: 18px 20px 14px; }
.panel-heading h3, .section-title-row h3, .event-heading h3 { margin: 0; font-size: 14px; font-weight: 650; }
.panel-heading .panel-kicker, .section-title-row .panel-kicker, .event-heading .panel-kicker { margin-bottom: 3px; }
.legend { display: flex; justify-content: flex-end; flex-wrap: wrap; gap: 10px 16px; }
.legend span { display: inline-flex; align-items: center; gap: 7px; color: var(--text-soft); font-size: 11px; white-space: nowrap; }
.legend-line { display: inline-block; width: 22px; height: 4px; border-radius: 3px; background: #68809a; }
.legend-line.proposed { background: #65c4ef; }
.legend-line.closed { background: #f17373; }
.legend-line.slow { background: #e8b65d; }
.legend-line.demo { height: 0; border-top: 2px dashed #a78bfa; background: transparent; }
.map-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 48px; padding: 0 20px; border-top: 1px solid #24354a; background: #0e1928; }
.map-controls { display: flex; align-items: center; gap: 7px; }
.map-controls button { width: 34px; min-height: 32px; padding: 0; font-size: 17px; }
.map-controls output { min-width: 48px; color: #d8e3f0; font-size: 11px; font-variant-numeric: tabular-nums; text-align: center; }
.map-controls .map-reset { width: auto; margin-left: 4px; padding: 0 10px; font-size: 10px; }
.map-hint { color: #8196ae; font-size: 10px; }
.network-viewport { height: min(700px, max(540px, calc(100vh - 230px))); overflow: hidden; border-top: 1px solid #24354a; border-bottom: 1px solid #24354a; background: #0c1624; cursor: grab; touch-action: none; }
.network-viewport.panning { cursor: grabbing; }
.network-stage { width: max(100%, 1360px); transform-origin: 0 0; user-select: none; }
.network-viewport:not(.panning) .network-stage { transition: transform .14s ease-out; }
.network-svg { display: block; width: 100%; height: auto; }
.track-line { fill: none; stroke: #61758d; stroke-width: 6; stroke-linecap: round; transition: stroke .2s ease, stroke-width .2s ease; }
.track-line.synthetic { stroke: #9a83e9; stroke-dasharray: 10 8; }
.track-line.proposed { stroke: #5fc4ef; stroke-width: 8; }
.track-line.blocked { stroke: #ef7178; stroke-dasharray: 11 7; }
.track-line.slow { stroke: #e8b65d; stroke-dasharray: 5 5; }
.track-line.recovery { stroke: #c28a6a; stroke-dasharray: 3 7; }
.track-line.occupied { stroke: #f6b653; stroke-width: 9; }
.track-line.chosen:not(.blocked):not(.proposed) { stroke: #b2c3d7; stroke-width: 8; }
.track-hit { stroke: transparent; stroke-width: 24; cursor: pointer; }
.segment-label { fill: #8196ad; font-size: 10px; paint-order: stroke; stroke: #0c1624; stroke-width: 4px; stroke-linejoin: round; pointer-events: none; }
.station-node circle { fill: #172b42; stroke: #b3c9dc; stroke-width: 2; }
.station-node circle.synthetic { fill: #291f49; stroke: #a78bfa; stroke-dasharray: 3 3; }
.station-label { fill: #e5edf6; font-size: 12px; font-weight: 650; paint-order: stroke; stroke: #0c1624; stroke-width: 4px; stroke-linejoin: round; }
.station-km { fill: #8196ad; font-size: 9px; letter-spacing: .04em; paint-order: stroke; stroke: #0c1624; stroke-width: 3px; stroke-linejoin: round; }
.train-pill { fill: #28618c; stroke: #b9e7ff; stroke-width: 1; }
.kind-local .train-pill { fill: #48715a; stroke: #b3f0c8; }
.kind-freight .train-pill { fill: #86602e; stroke: #ffe0a6; }
.train-marker { pointer-events: none; }
.train-leader { stroke: #91abc1; stroke-width: 1.2; stroke-dasharray: 2 3; opacity: .65; }
.train-dot { fill: #58c9ee; stroke: #0c1624; stroke-width: 3; }
.kind-local .train-dot { fill: #78d69b; }
.kind-freight .train-dot { fill: #f0b65d; }
.train-label { fill: white; font-size: 10px; font-weight: 750; letter-spacing: .02em; }
.train-marker.focused .train-pill { fill: #137c85; stroke: #b7fff2; stroke-width: 1.5; }
.train-focus-ring { fill: #51cfb122; stroke: #55d8bd; stroke-width: 1.6; }
.network-caption { gap: 12px; padding: 12px 20px 14px; color: var(--text-soft); font-size: 11px; }
.network-caption span:last-child { text-align: right; }

.dispatch-inspector { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.inspector-section { padding: 18px 20px; }
.section-title-row { gap: 10px; }
.incident-count { background: #2a202b; color: #f5a3a3; }
.fault-form { display: grid; grid-template-columns: 1fr 100px; gap: 9px; margin-top: 13px; }
.fault-form label:first-child { grid-column: 1 / -1; }
.fault-form select { width: 100%; }
.fault-button { grid-column: 1 / -1; border-color: #784545 !important; background: #482a33 !important; color: #ffd4d0 !important; }
.fault-button:hover:not(:disabled) { background: #60323c !important; }
.sensor-readout { display: grid; gap: 5px; margin-top: 11px; padding: 9px 10px; border-left: 2px solid #66788c; background: #0e1928; }
.sensor-readout.ok { border-color: #48c99a; }
.sensor-readout.warn { border-color: #d8ad59; }
.sensor-readout.danger { border-color: #e66e74; }
.sensor-indicator { display: flex; align-items: center; gap: 7px; font-size: 10px; }
.sensor-readout small { color: var(--text-soft); font-size: 9px; line-height: 1.4; }
.incident-list { display: grid; gap: 7px; margin-top: 10px; }
.incident-row { display: grid; gap: 7px; padding-top: 8px; border-top: 1px solid #2a3b50; }
.incident-row > div { display: grid; gap: 3px; }
.incident-row strong { color: #ffc4c4; font-size: 10px; }
.incident-row span { color: var(--text-soft); font-size: 9px; }
.text-button { justify-self: start; min-height: 27px !important; padding: 0 8px !important; color: #b9d4ff !important; font-size: 9px !important; }
.proposal-state { text-transform: uppercase; letter-spacing: .05em; }
.proposal-state.pending { background: #322b1d; color: #f1ca77; }
.proposal-state.applied { background: #17352f; color: #72ddb6; }
.proposal-state.rejected { background: #3b2630; color: #ef9ca2; }
.proposal-note { margin: 10px 0; color: var(--text-soft); font-size: 9px; line-height: 1.45; }
.proposal-plans { display: grid; gap: 7px; max-height: 300px; overflow-y: auto; }
.plan-row { padding: 8px 9px; border-left: 2px solid #415a73; background: #0e1928; }
.plan-row.selected { border-color: #65c4ef; }
.plan-row-head { justify-content: space-between; gap: 8px; }
.plan-row-head strong { font-size: 11px; }
.plan-row-head span, .plan-row small { color: var(--text-soft); font-size: 9px; }
.plan-row p { margin: 5px 0; color: #c9d7e8; font-size: 9px; line-height: 1.5; }
.plan-impact { gap: 9px; flex-wrap: wrap; color: #73d9ba; font-size: 9px; }
.plan-row small { display: block; margin-top: 5px; line-height: 1.4; }
.proposal-actions { gap: 7px; margin-top: 10px; }
.proposal-actions button { flex: 1; padding: 0 7px; font-size: 9px; }
.score-line { gap: 8px; margin-top: 9px; color: #8196ae; font-size: 8px; }
.score-line span:last-child { text-align: right; }
.empty-state { margin: 12px 0 4px; color: var(--text-soft); font-size: 10px; line-height: 1.5; }

.timetable-panel { padding: 16px 18px 6px; }
.timetable-heading { padding-bottom: 10px; }
.train-filter { min-width: 145px; }
.train-filter select { height: 30px; }
.table-scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; white-space: nowrap; text-align: left; }
th { padding: 8px 10px; border-top: 1px solid #2a3b50; color: #8196ae; font-size: 9px; font-weight: 600; }
td { padding: 9px 10px; border-top: 1px solid #26374b; color: #c5d2e1; font-size: 10px; }
tbody tr { cursor: pointer; transition: background .14s ease; }
tbody tr:hover, tbody tr.row-focused { background: #182a3e; }
td strong { color: #e5edf6; }
td small { display: block; margin-top: 2px; color: #9a83e9; font-size: 8px; }
.delay-value { color: #ffc16d; }
.train-state { padding: 4px 7px; background: #1d2d41; font-size: 8px; }
.train-state.moving { color: #8bdcff; }
.train-state.emergency_hold, .train-state.held { background: #402931; color: #ffaaaa; }
.train-state.waiting { color: #f4ce81; }

.event-strip { display: grid; grid-template-columns: 200px 1fr; gap: 14px; padding: 16px 18px; }
.event-heading { align-self: start; }
.event-strip ol { display: grid; gap: 5px; max-height: 122px; overflow-y: auto; margin: 0; padding: 0; list-style: none; }
.event-strip li { display: grid; grid-template-columns: 48px 1fr; gap: 8px; color: #c4d0df; font-size: 9px; line-height: 1.4; }
.event-strip time { color: #81a2c4; font-variant-numeric: tabular-nums; }
.dispatch-footnote { gap: 10px; color: #8196ae; font-size: 8px; }
.dispatch-footnote span:last-child { text-align: right; }

@media (max-width: 1000px) {
  .dispatch-inspector { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 700px) {
  .dispatch-topline, .dispatch-toolbar { align-items: flex-start; flex-direction: column; }
  .dispatch-statuses { justify-content: flex-start; }
  .dispatch-toolbar { gap: 11px; }
  .toolbar-select { width: 100%; }
  .toolbar-select select { width: 100%; }
  .clock-controls { width: 100%; }
  .sim-clock { align-self: flex-end; margin-top: -46px; }
  .dispatch-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .dispatch-metrics > div { border-bottom: 1px solid var(--line); }
  .dispatch-metrics > div:nth-child(2) { border-right: 0; }
  .dispatch-metrics > div:nth-child(3) { padding-left: 0; }
  .panel-heading { align-items: flex-start; flex-direction: column; }
  .legend { justify-content: flex-start; }
  .map-toolbar { align-items: flex-start; flex-direction: column; justify-content: center; padding: 10px 14px; }
  .network-viewport { height: 560px; }
  .dispatch-inspector { grid-template-columns: minmax(0, 1fr); }
  .event-strip { grid-template-columns: 1fr; }
  .dispatch-footnote { align-items: flex-start; flex-direction: column; }
  .dispatch-footnote span:last-child { text-align: left; }
}
@media (prefers-reduced-motion: reduce) {
  .dispatch-workspace *, .dispatch-workspace *::before, .dispatch-workspace *::after { scroll-behavior: auto !important; transition-duration: .01ms !important; }
}
</style>
