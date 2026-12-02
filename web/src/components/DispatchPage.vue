<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import {
  AlertTriangle,
  CircleCheck,
  Map,
  Route,
  TrainFront,
} from 'lucide-vue-next'
import {
  demoSegments,
  demoStations,
  demoTrains,
  findShortestRoute,
} from '@/lib/rail-network'

const props = defineProps({
  snapshot: {
    type: Object,
    default: () => ({ online: false, status: 'OFFLINE', sample: null }),
  },
})

const mapMode = ref('schematic')
const selectedTrainId = ref('T01')
const originId = ref('A')
const destinationId = ref('F')
const manualSegmentBlocks = ref({})
const dispatchedRoutes = ref({})
const mapsLoading = ref(false)
const mapsError = ref('')
const mapElement = ref(null)

const googleMapsKey = import.meta.env.VITE_GOOGLE_MAPS_API_KEY?.trim() ?? ''
const stationById = Object.fromEntries(demoStations.map((station) => [station.id, station]))
let googleMap = null
let googleOverlays = []
let mapsScriptPromise = null

const currentDispatch = computed(() => dispatchedRoutes.value[selectedTrainId.value] ?? null)
const online = computed(() => Boolean(props.snapshot?.online))
const sensorAbnormal = computed(() => online.value && props.snapshot.status === 'ABNORMAL')
const hasManualBdOverride = computed(() => Object.hasOwn(manualSegmentBlocks.value, 'BD'))
const sample = computed(() => online.value ? props.snapshot.sample : null)
const ratio = computed(() => Number.isFinite(sample.value?.filtered_ratio)
  ? sample.value.filtered_ratio
  : 0.1427)
const threshold = computed(() => Number.isFinite(sample.value?.threshold)
  ? sample.value.threshold
  : 0.45)

watch(selectedTrainId, (trainId) => {
  const train = demoTrains.find((item) => item.id === trainId)
  if (!train) return
  originId.value = train.origin
  destinationId.value = train.destination
}, { immediate: true })

function isSegmentBlocked(segmentId) {
  if (Object.hasOwn(manualSegmentBlocks.value, segmentId)) {
    return manualSegmentBlocks.value[segmentId]
  }
  if (segmentId !== 'BD') return false
  return online.value ? props.snapshot.status !== 'NORMAL' : true
}

const blockedSegmentIds = computed(() =>
  demoSegments.filter((segment) => isSegmentBlocked(segment.id)).map((segment) => segment.id),
)
const reservedByOthers = computed(() =>
  Object.entries(dispatchedRoutes.value)
    .filter(([trainId]) => trainId !== selectedTrainId.value)
    .flatMap(([, route]) => route.segmentIds),
)
const unavailableSegmentIds = computed(() => [
  ...new Set([...blockedSegmentIds.value, ...reservedByOthers.value]),
])
const suggestedRoute = computed(() => findShortestRoute(
  demoStations,
  demoSegments,
  originId.value,
  destinationId.value,
  unavailableSegmentIds.value,
))
const shownRoute = computed(() => currentDispatch.value ?? suggestedRoute.value)
const lockedCount = computed(() => blockedSegmentIds.value.length)
const routeSegmentIds = computed(() => shownRoute.value?.segmentIds ?? [])
const routeStationText = computed(() => shownRoute.value?.stationIds.join(' → ') ?? 'Không có tuyến khả dụng')
const initialRoute = computed(() => findShortestRoute(
  demoStations,
  demoSegments,
  originId.value,
  destinationId.value,
))
const initialRouteText = computed(() => initialRoute.value?.stationIds.join(' → ') ?? 'Không có tuyến ban đầu')
const initialRouteBlocked = computed(() => initialRoute.value?.segmentIds
  .some((segmentId) => blockedSegmentIds.value.includes(segmentId)) ?? false)
const selectedRouteConflict = computed(() => shownRoute.value?.segmentIds.some((segmentId) =>
  blockedSegmentIds.value.includes(segmentId) || reservedByOthers.value.includes(segmentId),
) ?? false)
const routeStatusText = computed(() => {
  if (!shownRoute.value) return 'Không tìm thấy tuyến khả dụng'
  return selectedRouteConflict.value ? 'Có xung đột' : 'Không xung đột'
})
const routeAlertTitle = computed(() => {
  if (sensorAbnormal.value) {
    return isSegmentBlocked('BD')
      ? 'Mối nối B–D bất thường'
      : 'Mối nối bất thường · đoạn ray đang mở mô phỏng'
  }
  if (hasManualBdOverride.value) {
    return isSegmentBlocked('BD')
      ? 'Đoạn B–D khóa thủ công'
      : 'Đoạn B–D mở thủ công trong mô phỏng'
  }
  if (isSegmentBlocked('BD')) {
    return online.value
      ? 'Đoạn B–D chưa đủ dữ liệu xác nhận'
      : 'Mối nối B–D bất thường (dữ liệu mô phỏng)'
  }
  return online.value ? 'Mối nối B–D đang bình thường' : 'Đoạn B–D đang mở mô phỏng'
})
const routeAlertTone = computed(() => {
  if (sensorAbnormal.value || (!online.value && !hasManualBdOverride.value)) return 'danger'
  if (isSegmentBlocked('BD') || !online.value || props.snapshot.status !== 'NORMAL') return 'caution'
  return 'clear'
})
const mapCenter = {
  lat: 21.0285,
  lng: 105.877,
}

function formatDistance(value) {
  if (!Number.isFinite(value)) return '—'
  return `${Number(value.toFixed(1)).toLocaleString('vi-VN')} km`
}

function formatRatio(value) {
  return Number(value).toLocaleString('vi-VN', {
    minimumFractionDigits: 4,
    maximumFractionDigits: 4,
  })
}

function formatThreshold(value) {
  return Number(value).toLocaleString('vi-VN', {
    maximumFractionDigits: 2,
  })
}

function isReservedByOther(segmentId) {
  return reservedByOthers.value.includes(segmentId)
}

function toggleSegment(segmentId) {
  manualSegmentBlocks.value = {
    ...manualSegmentBlocks.value,
    [segmentId]: !isSegmentBlocked(segmentId),
  }
}

function dispatchSelectedTrain() {
  if (!suggestedRoute.value || currentDispatch.value) return
  dispatchedRoutes.value = {
    ...dispatchedRoutes.value,
    [selectedTrainId.value]: { ...suggestedRoute.value },
  }
}

function releaseSelectedTrain() {
  const next = { ...dispatchedRoutes.value }
  delete next[selectedTrainId.value]
  dispatchedRoutes.value = next
}

function loadGoogleMaps() {
  if (window.google?.maps) return Promise.resolve(window.google.maps)
  if (mapsScriptPromise) return mapsScriptPromise
  if (!googleMapsKey) {
    return Promise.reject(new Error('Thiếu VITE_GOOGLE_MAPS_API_KEY. Hãy cấu hình key trong web/.env.local rồi khởi động lại Vite.'))
  }

  mapsScriptPromise = new Promise((resolve, reject) => {
    const script = document.createElement('script')
    script.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(googleMapsKey)}&v=weekly`
    script.async = true
    script.defer = true
    script.onload = () => window.google?.maps
      ? resolve(window.google.maps)
      : reject(new Error('Google Maps chưa khởi tạo được.'))
    script.onerror = () => reject(new Error('Không tải được Google Maps. Kiểm tra kết nối Internet và API key.'))
    document.head.appendChild(script)
  }).catch((error) => {
    mapsScriptPromise = null
    throw error
  })

  return mapsScriptPromise
}

function clearGoogleOverlays() {
  googleOverlays.forEach((overlay) => overlay.setMap(null))
  googleOverlays = []
}

function drawGoogleMap() {
  if (!googleMap || !window.google?.maps) return
  clearGoogleOverlays()

  const maps = window.google.maps
  const blocked = new Set(blockedSegmentIds.value)
  const reserved = new Set(reservedByOthers.value)
  const route = new Set(routeSegmentIds.value)

  for (const segment of demoSegments) {
    const from = stationById[segment.from]
    const to = stationById[segment.to]
    const isBlocked = blocked.has(segment.id)
    const isReserved = reserved.has(segment.id)
    const isSelected = route.has(segment.id)
    const color = isBlocked
      ? '#ff7373'
      : isReserved
        ? '#f97316'
        : isSelected
          ? '#2dd4a4'
          : '#718096'

    const line = new maps.Polyline({
      map: googleMap,
      path: [{ lat: from.lat, lng: from.lng }, { lat: to.lat, lng: to.lng }],
      geodesic: true,
      strokeColor: color,
      strokeOpacity: isBlocked ? 0.95 : 0.9,
      strokeWeight: isSelected ? 6 : 4,
      ...(isBlocked ? { icons: [{
        icon: { path: 'M 0,-1 0,1', strokeOpacity: 1, scale: 4 },
        offset: '0',
        repeat: '16px',
      }] } : {}),
    })
    googleOverlays.push(line)
  }

  for (const station of demoStations) {
    const marker = new maps.Marker({
      map: googleMap,
      position: { lat: station.lat, lng: station.lng },
      title: station.name,
      label: { text: station.id, color: '#ffffff', fontWeight: '700' },
      icon: {
        path: maps.SymbolPath.CIRCLE,
        fillColor: '#254263',
        fillOpacity: 1,
        strokeColor: '#c3d0df',
        strokeWeight: 2,
        scale: 15,
      },
    })
    googleOverlays.push(marker)
  }
}

async function showGoogleMap() {
  if (!googleMapsKey) {
    mapsError.value = 'Thiếu VITE_GOOGLE_MAPS_API_KEY. Hãy cấu hình key trong web/.env.local rồi khởi động lại Vite.'
    return
  }

  mapsLoading.value = true
  mapsError.value = ''

  try {
    const maps = await loadGoogleMaps()
    await nextTick()
    if (!mapElement.value) return
    if (!googleMap) {
      googleMap = new maps.Map(mapElement.value, {
        center: mapCenter,
        zoom: 13,
        mapTypeControl: false,
        streetViewControl: false,
        fullscreenControl: false,
        clickableIcons: false,
      })
    }
    drawGoogleMap()
  } catch (error) {
    mapsError.value = error instanceof Error ? error.message : 'Không thể tải Google Maps.'
  } finally {
    mapsLoading.value = false
  }
}

watch(mapMode, (mode) => {
  if (mode === 'google') showGoogleMap()
})

watch(
  () => [
    blockedSegmentIds.value.join(','),
    reservedByOthers.value.join(','),
    routeSegmentIds.value.join(','),
  ],
  () => {
    if (mapMode.value === 'google') drawGoogleMap()
  },
)

onBeforeUnmount(() => clearGoogleOverlays())
</script>

<template>
  <main class="dispatch-main">
    <header class="dispatch-header">
      <div>
        <div class="dispatch-eyebrow">HÀ NỘI · MẠNG LƯỚI MÔ PHỎNG</div>
        <h2>Điều phối tuyến</h2>
        <p>Tìm tuyến ngắn nhất, tránh đoạn ray đang khóa hoặc được tàu khác giữ.</p>
      </div>

      <div class="map-mode" role="group" aria-label="Chế độ hiển thị mạng lưới">
        <button
          type="button"
          :class="{ active: mapMode === 'schematic' }"
          :aria-pressed="mapMode === 'schematic'"
          @click="mapMode = 'schematic'"
        >
          <Route :size="16" aria-hidden="true" />
          Sơ đồ mạng
        </button>
        <button
          type="button"
          :class="{ active: mapMode === 'google' }"
          :aria-pressed="mapMode === 'google'"
          @click="mapMode = 'google'"
        >
          <Map :size="16" aria-hidden="true" />
          Google Maps
        </button>
      </div>
    </header>

    <section class="dispatch-stats" aria-label="Tổng quan mạng lưới">
      <article class="dispatch-stat">
        <span>Đoạn đường</span>
        <strong>{{ String(demoSegments.length).padStart(2, '0') }}</strong>
      </article>
      <article class="dispatch-stat locked">
        <span>Bị khóa</span>
        <strong>{{ String(lockedCount).padStart(2, '0') }}</strong>
      </article>
      <article class="dispatch-stat trains">
        <span>Đoàn tàu</span>
        <strong>{{ String(demoTrains.length).padStart(2, '0') }}</strong>
      </article>
    </section>

    <section class="network-panel" aria-labelledby="network-heading">
      <div class="network-panel-head">
        <div>
          <h3 id="network-heading">Mạng lưới đường ray</h3>
          <p>Chọn một đoạn ray trên sơ đồ để đóng hoặc mở trong mô phỏng.</p>
        </div>
        <div class="network-legend" aria-label="Chú giải">
          <span><i class="legend-line open" />Thông tuyến</span>
          <span><i class="legend-line active" />Tuyến đề xuất</span>
          <span><i class="legend-line closed" />Đang khóa</span>
        </div>
      </div>

      <div v-show="mapMode === 'schematic'" class="network-canvas">
        <svg
          class="network-svg"
          viewBox="0 0 900 520"
          role="img"
          aria-label="Sơ đồ mô phỏng sáu ga và bảy đoạn đường ray"
        >
          <g v-for="segment in demoSegments" :key="segment.id">
            <line
              :x1="stationById[segment.from].x"
              :y1="stationById[segment.from].y"
              :x2="stationById[segment.to].x"
              :y2="stationById[segment.to].y"
              :class="[
                'network-segment',
                {
                  selected: routeSegmentIds.includes(segment.id),
                  blocked: isSegmentBlocked(segment.id),
                  reserved: isReservedByOther(segment.id),
                },
              ]"
            />
            <line
              :x1="stationById[segment.from].x"
              :y1="stationById[segment.from].y"
              :x2="stationById[segment.to].x"
              :y2="stationById[segment.to].y"
              class="network-segment-hit"
              role="button"
              tabindex="0"
              :aria-label="`${isSegmentBlocked(segment.id) ? 'Mở' : 'Đóng'} đoạn ${segment.from}–${segment.to}`"
              @click="toggleSegment(segment.id)"
              @keydown.enter.prevent="toggleSegment(segment.id)"
              @keydown.space.prevent="toggleSegment(segment.id)"
            />
          </g>

          <g v-for="segment in demoSegments.filter((item) => isSegmentBlocked(item.id))" :key="`lock-${segment.id}`">
            <circle
              :cx="(stationById[segment.from].x + stationById[segment.to].x) / 2"
              :cy="(stationById[segment.from].y + stationById[segment.to].y) / 2"
              r="24"
              class="blocked-marker"
              aria-hidden="true"
            />
            <path
              :d="`M ${(stationById[segment.from].x + stationById[segment.to].x) / 2 - 10} ${(stationById[segment.from].y + stationById[segment.to].y) / 2 - 10} l 20 20 m 0 -20 l -20 20`"
              class="blocked-cross"
              aria-hidden="true"
            />
          </g>

          <g v-for="train in demoTrains" :key="train.id" class="train-marker">
            <rect
              :x="train.segmentId === 'CE' ? 402 : 685"
              :y="train.segmentId === 'CE' ? 418 : 333"
              width="96"
              height="56"
              rx="11"
              :class="['train-tag', train.id === 'T01' ? 'blue' : 'orange']"
            />
            <text
              :x="train.segmentId === 'CE' ? 450 : 733"
              :y="train.segmentId === 'CE' ? 453 : 368"
              class="train-tag-label"
              text-anchor="middle"
            >{{ train.id }}</text>
          </g>

          <g v-for="station in demoStations" :key="station.id" class="station-node">
            <circle :cx="station.x" :cy="station.y" r="34" />
            <text :x="station.x" :y="station.y + 8" text-anchor="middle">{{ station.id }}</text>
            <title>{{ station.name }}</title>
          </g>
        </svg>
      </div>

      <div v-show="mapMode === 'google'" class="google-map-wrap">
        <div ref="mapElement" class="google-map-canvas" aria-label="Bản đồ Google Maps với mạng ray mô phỏng" />
        <div v-if="mapsLoading" class="map-message">Đang tải Google Maps…</div>
        <div v-if="mapsError" class="map-message map-error" role="status">{{ mapsError }}</div>
      </div>
    </section>

    <section class="route-panel" aria-labelledby="route-heading">
      <div :class="['route-alert', routeAlertTone]" role="status" aria-live="polite">
        <AlertTriangle v-if="routeAlertTone !== 'clear'" :size="18" aria-hidden="true" />
        <CircleCheck v-else :size="18" aria-hidden="true" />
        <div class="route-alert-copy">
          <strong>{{ routeAlertTitle }}</strong>
          <span>R sau lọc: {{ formatRatio(ratio) }} · Ngưỡng: {{ formatThreshold(threshold) }}</span>
        </div>
        <span :class="['data-source', online ? 'live' : 'sample']">
          {{ online ? 'Dữ liệu cảm biến' : 'Số liệu mẫu' }}
        </span>
      </div>

      <div class="route-controls">
        <label>
          <span>Đoàn tàu</span>
          <select v-model="selectedTrainId" aria-label="Chọn đoàn tàu">
            <option v-for="train in demoTrains" :key="train.id" :value="train.id">
              {{ train.name }}
            </option>
          </select>
        </label>
        <label>
          <span>Ga đi</span>
          <select v-model="originId" aria-label="Chọn ga đi" :disabled="Boolean(currentDispatch)">
            <option v-for="station in demoStations" :key="station.id" :value="station.id">
              {{ station.id }} · {{ station.name }}
            </option>
          </select>
        </label>
        <label>
          <span>Ga đến</span>
          <select v-model="destinationId" aria-label="Chọn ga đến" :disabled="Boolean(currentDispatch)">
            <option v-for="station in demoStations" :key="station.id" :value="station.id">
              {{ station.id }} · {{ station.name }}
            </option>
          </select>
        </label>
        <button
          v-if="!currentDispatch"
          type="button"
          class="dispatch-action"
          :disabled="!suggestedRoute"
          @click="dispatchSelectedTrain"
        >
          <TrainFront :size="17" aria-hidden="true" />
          Điều phối tàu
        </button>
        <button v-else type="button" class="release-action" @click="releaseSelectedTrain">
          Nhả tuyến {{ selectedTrainId }}
        </button>
      </div>

      <div class="route-details">
        <h3 id="route-heading">Thông tin lộ trình</h3>
        <div class="route-row">
          <span>Tuyến ban đầu</span>
          <strong :class="{ crossed: initialRouteBlocked }">{{ initialRouteText }}</strong>
        </div>
        <div class="route-row">
          <span>{{ currentDispatch ? 'Tuyến đang giữ' : initialRouteBlocked ? 'Tuyến thay thế' : 'Tuyến ngắn nhất' }}</span>
          <strong class="suggested-route">{{ routeStationText }}</strong>
        </div>
        <div class="route-footer">
          <div class="route-distance">
            <span>Quãng đường mới</span>
            <strong>{{ formatDistance(shownRoute?.distanceKm) }}</strong>
          </div>
          <div class="conflict-check">
            <span>Kiểm tra xung đột lịch mẫu</span>
            <strong :class="selectedRouteConflict || !shownRoute ? 'conflict' : 'safe'">
              {{ routeStatusText }}
            </strong>
          </div>
        </div>
        <div class="reservation-note">
          <span>{{ selectedTrainId }}: {{ currentDispatch ? 'đang giữ các đoạn ray trong tuyến' : 'chưa giữ tuyến' }}</span>
          <span v-if="reservedByOthers.length">{{ reservedByOthers.length }} đoạn đang được tàu khác giữ</span>
          <span v-else>Các tuyến được giữ đến khi nhả thủ công</span>
        </div>
      </div>
    </section>

    <p class="dispatch-disclaimer">
      Giao diện mô phỏng điều phối, không gửi lệnh đến tàu thật. Dữ liệu mạng ray và đoàn tàu là dữ liệu mẫu.
    </p>
  </main>
</template>

<style scoped>
.dispatch-main {
  display: grid;
  gap: 14px;
  min-width: 0;
}

.dispatch-header {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
}

.dispatch-eyebrow {
  color: #8ea3bd;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.14em;
}

.dispatch-header h2 {
  margin: 5px 0 0;
  font-size: clamp(21px, 3vw, 28px);
  letter-spacing: -0.035em;
}

.dispatch-header p {
  margin: 5px 0 0;
  color: #aab9cb;
  font-size: 13px;
}

.map-mode {
  display: inline-flex;
  flex: 0 0 auto;
  gap: 4px;
  padding: 4px;
  border: 1px solid #2a3b52;
  border-radius: 11px;
  background: #101b2b;
}

.map-mode button {
  display: inline-flex;
  min-height: 38px;
  align-items: center;
  justify-content: center;
  gap: 7px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #9aadc5;
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}

.map-mode button.active {
  background: #2143ad;
  color: #fff;
}

.dispatch-stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.dispatch-stat {
  display: grid;
  min-height: 76px;
  align-content: space-between;
  gap: 7px;
  padding: 12px 14px;
  border-radius: 10px;
  background: #18263b;
}

.dispatch-stat span {
  color: #c2ccda;
  font-size: 13px;
}

.dispatch-stat strong {
  color: #f3f6fb;
  font-size: 26px;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}

.dispatch-stat.locked strong {
  color: #ff7373;
}

.dispatch-stat.trains strong {
  color: #60a5fa;
}

.network-panel,
.route-panel {
  min-width: 0;
  overflow: hidden;
  border-radius: 11px;
  background: #18263b;
}

.network-panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 18px;
  padding: 15px 16px 0;
}

.network-panel-head h3,
.route-details h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
}

.network-panel-head p {
  margin: 5px 0 0;
  color: #91a2b9;
  font-size: 11px;
}

.network-legend {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 10px 14px;
  color: #aebbd0;
  font-size: 10px;
}

.network-legend span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}

.legend-line {
  width: 20px;
  height: 0;
  border-top: 4px solid #718096;
  border-radius: 5px;
}

.legend-line.active {
  border-color: #2dd4a4;
}

.legend-line.closed {
  border-color: #ff7373;
  border-top-style: dashed;
}

.network-canvas {
  padding: 4px 8px 8px;
}

.network-svg {
  display: block;
  width: 100%;
  height: auto;
  overflow: visible;
}

.network-segment {
  stroke: #68788f;
  stroke-width: 10;
  stroke-linecap: round;
  transition: stroke 180ms ease, opacity 180ms ease;
}

.network-segment.selected {
  stroke: #2dd4a4;
  stroke-width: 11;
  stroke-dasharray: 18 0;
  animation: route-flow 1.6s linear infinite;
}

.network-segment.reserved {
  stroke: #f97316;
}

.network-segment.blocked {
  stroke: #ff7373;
  stroke-width: 10;
  stroke-dasharray: 16 13;
}

.network-segment-hit {
  stroke: transparent;
  stroke-width: 28;
  cursor: pointer;
}

.network-segment-hit:focus-visible {
  stroke: #ffffff44;
  outline: none;
}

.blocked-marker {
  fill: #e62727;
  stroke: #18263b;
  stroke-width: 3;
  pointer-events: none;
}

.blocked-cross {
  fill: none;
  stroke: #fff;
  stroke-linecap: round;
  stroke-width: 5;
  pointer-events: none;
}

.station-node circle {
  fill: #294361;
  stroke: #a4b4c8;
  stroke-width: 3;
}

.station-node text {
  fill: #f7f9fc;
  font-size: 29px;
  font-weight: 600;
  pointer-events: none;
}

.train-tag.blue {
  fill: #2563eb;
}

.train-tag.orange {
  fill: #ea580c;
}

.train-tag-label {
  fill: #fff;
  font-size: 22px;
  font-weight: 600;
  pointer-events: none;
}

.google-map-wrap {
  position: relative;
  min-height: 340px;
  margin: 12px;
  overflow: hidden;
  border-radius: 9px;
  background: #111d2e;
}

.google-map-canvas {
  width: 100%;
  height: 420px;
}

.map-message {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  padding: 24px;
  background: #111d2ecc;
  color: #c7d2e2;
  font-size: 13px;
  text-align: center;
}

.map-error {
  color: #ffb6a9;
}

.route-panel {
  padding: 15px 16px 13px;
}

.route-alert {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  min-width: 0;
  padding-bottom: 13px;
  border-bottom: 1px solid #34465d;
}

.route-alert.danger {
  color: #ff7373;
}

.route-alert.caution {
  color: #f4c56e;
}

.route-alert.clear {
  color: #2dd4a4;
}

.route-alert-copy {
  display: grid;
  min-width: 0;
  flex: 1;
  gap: 6px;
}

.route-alert-copy strong {
  font-size: 15px;
}

.route-alert-copy span {
  color: #c0cada;
  font-size: 12px;
}

.data-source {
  flex: 0 0 auto;
  font-size: 10px;
}

.data-source.live {
  color: #6ee7b7;
}

.data-source.sample {
  color: #91a2b9;
}

.route-controls {
  display: grid;
  grid-template-columns: 1.1fr 1fr 1fr auto;
  align-items: end;
  gap: 10px;
  padding: 14px 0;
  border-bottom: 1px solid #34465d;
}

.route-controls label {
  display: grid;
  min-width: 0;
  gap: 5px;
  color: #aab9cb;
  font-size: 11px;
}

.route-controls select {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  height: 38px;
  border: 1px solid #3b4e68;
  border-radius: 7px;
  background: #111d2e;
  color: #e6edf7;
  padding: 0 9px;
  font: inherit;
}

.dispatch-action,
.release-action {
  display: inline-flex;
  min-height: 38px;
  align-items: center;
  justify-content: center;
  gap: 7px;
  border: 0;
  border-radius: 7px;
  background: #2253ce;
  color: white;
  padding: 0 13px;
  font: inherit;
  font-size: 12px;
  font-weight: 650;
  white-space: nowrap;
  cursor: pointer;
}

.dispatch-action:disabled {
  background: #46546b;
  color: #aebbd0;
  cursor: not-allowed;
}

.release-action {
  background: #435168;
}

.route-details {
  display: grid;
  gap: 12px;
  padding-top: 14px;
}

.route-details h3 {
  font-size: 14px;
}

.route-row {
  display: grid;
  gap: 4px;
}

.route-row span,
.route-distance span,
.conflict-check span {
  color: #c0cada;
  font-size: 12px;
}

.route-row strong {
  color: #d2dae6;
  font-size: 15px;
  font-weight: 500;
  overflow-wrap: anywhere;
}

.route-row strong.crossed {
  color: #91a2b9;
  text-decoration: line-through;
}

.route-row strong.suggested-route {
  color: #2dd4a4;
  font-size: 17px;
  font-weight: 700;
}

.route-footer {
  display: flex;
  align-items: end;
  justify-content: space-between;
  gap: 20px;
  padding-top: 1px;
}

.route-distance,
.conflict-check {
  display: grid;
  gap: 4px;
}

.route-distance strong {
  color: #e7edf6;
  font-size: 17px;
  font-variant-numeric: tabular-nums;
}

.conflict-check {
  justify-items: end;
  text-align: right;
}

.conflict-check strong {
  font-size: 15px;
  font-weight: 500;
}

.conflict-check strong.safe {
  color: #2dd4a4;
}

.conflict-check strong.conflict {
  color: #ff7373;
}

.reservation-note {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  border-top: 1px solid #34465d;
  padding-top: 10px;
  color: #91a2b9;
  font-size: 10px;
}

.dispatch-disclaimer {
  margin: 0;
  color: #aab9cb;
  font-size: 11px;
}

@keyframes route-flow {
  to { stroke-dasharray: 18 18; }
}

@media (prefers-reduced-motion: reduce) {
  .network-segment,
  .network-segment.selected {
    animation: none;
    transition: none;
  }
}

@media (max-width: 800px) {
  .dispatch-header {
    align-items: flex-start;
    flex-direction: column;
  }

  .map-mode {
    width: 100%;
  }

  .map-mode button {
    flex: 1;
  }

  .network-panel-head {
    flex-direction: column;
    gap: 10px;
  }

  .network-legend {
    justify-content: flex-start;
  }

  .route-controls {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .dispatch-action,
  .release-action {
    grid-column: span 2;
  }

  .google-map-wrap {
    min-height: 300px;
  }

  .google-map-canvas {
    height: 360px;
  }
}

@media (max-width: 460px) {
  .dispatch-main {
    gap: 10px;
  }

  .dispatch-header p {
    font-size: 11px;
  }

  .dispatch-stat {
    min-height: 65px;
    padding: 10px;
  }

  .dispatch-stat span {
    font-size: 11px;
  }

  .dispatch-stat strong {
    font-size: 23px;
  }

  .network-panel-head {
    padding: 13px 12px 0;
  }

  .network-panel-head p {
    max-width: 28ch;
  }

  .network-canvas {
    padding: 4px 2px 5px;
  }

  .network-svg {
    min-height: 210px;
  }

  .network-legend {
    gap: 8px;
  }

  .network-legend span {
    font-size: 9px;
  }

  .route-panel {
    padding: 13px 12px 11px;
  }

  .route-alert {
    flex-wrap: wrap;
  }

  .data-source {
    width: 100%;
    padding-left: 27px;
  }

  .route-footer {
    align-items: flex-start;
    flex-direction: column;
    gap: 12px;
  }

  .conflict-check {
    justify-items: start;
    text-align: left;
  }

  .reservation-note {
    flex-direction: column;
    gap: 5px;
  }
}
</style>
