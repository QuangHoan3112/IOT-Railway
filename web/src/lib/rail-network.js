export const demoStations = [
  { id: 'A', name: 'Ga A', x: 66, y: 280, lat: 21.0285, lng: 105.8542 },
  { id: 'B', name: 'Ga B', x: 290, y: 112, lat: 21.036, lng: 105.866 },
  { id: 'C', name: 'Ga C', x: 290, y: 448, lat: 21.021, lng: 105.866 },
  { id: 'D', name: 'Ga D', x: 610, y: 112, lat: 21.036, lng: 105.889 },
  { id: 'E', name: 'Ga E', x: 610, y: 448, lat: 21.021, lng: 105.889 },
  { id: 'F', name: 'Ga F', x: 834, y: 280, lat: 21.0285, lng: 105.901 },
]

export const demoSegments = [
  { id: 'AB', from: 'A', to: 'B', lengthKm: 2 },
  { id: 'AC', from: 'A', to: 'C', lengthKm: 2.5 },
  { id: 'BD', from: 'B', to: 'D', lengthKm: 2 },
  { id: 'BE', from: 'B', to: 'E', lengthKm: 5 },
  { id: 'CE', from: 'C', to: 'E', lengthKm: 3 },
  { id: 'DF', from: 'D', to: 'F', lengthKm: 2 },
  { id: 'EF', from: 'E', to: 'F', lengthKm: 3.5 },
]

export const demoTrains = [
  { id: 'T01', name: 'T01', origin: 'A', destination: 'F', segmentId: 'CE' },
  { id: 'T02', name: 'T02', origin: 'D', destination: 'F', segmentId: 'EF' },
]

export function findShortestRoute(stations, segments, originId, destinationId, unavailable = []) {
  if (!stations.some((station) => station.id === originId)
    || !stations.some((station) => station.id === destinationId)) return null

  if (originId === destinationId) {
    return { stationIds: [originId], segmentIds: [], distanceKm: 0 }
  }

  const unavailableIds = new Set(unavailable)
  const distances = new Map(stations.map((station) => [station.id, Infinity]))
  const previous = new Map()
  const remaining = new Set(stations.map((station) => station.id))
  distances.set(originId, 0)

  while (remaining.size) {
    let current = null
    let currentDistance = Infinity

    for (const stationId of remaining) {
      const distance = distances.get(stationId)
      if (distance < currentDistance) {
        current = stationId
        currentDistance = distance
      }
    }

    if (current === null || current === destinationId) break
    remaining.delete(current)

    for (const segment of segments) {
      if (unavailableIds.has(segment.id)) continue

      const next = segment.from === current
        ? segment.to
        : segment.to === current
          ? segment.from
          : null

      if (!next || !remaining.has(next)) continue

      const distance = currentDistance + segment.lengthKm
      if (distance < distances.get(next)) {
        distances.set(next, distance)
        previous.set(next, { stationId: current, segmentId: segment.id })
      }
    }
  }

  if (!Number.isFinite(distances.get(destinationId))) return null

  const stationIds = [destinationId]
  const segmentIds = []
  let cursor = destinationId

  while (cursor !== originId) {
    const step = previous.get(cursor)
    if (!step) return null
    segmentIds.unshift(step.segmentId)
    stationIds.unshift(step.stationId)
    cursor = step.stationId
  }

  return {
    stationIds,
    segmentIds,
    distanceKm: distances.get(destinationId),
  }
}
