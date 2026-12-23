#include <Wire.h>
#include <math.h>
#include <ESP8266WiFi.h>
#include "v1_algorithm.h"
extern "C" {
#include <user_interface.h>
}
using namespace railway;

const uint8_t S1 = 0x68, S2 = 0x69;
const uint8_t PIN_LED_YELLOW = D5, PIN_LED_RED = D6, PIN_BUZZER = D7, PIN_LED_GREEN = D8;

// Select one of Mode::Consecutive, Mode::Hysteresis, Mode::Sliding here.
Config makeConfig() {
  Config c;
#if defined(RAILWAY_CONSECUTIVE)
  c.mode = Mode::Consecutive;
#elif defined(RAILWAY_HYSTERESIS)
  c.mode = Mode::Hysteresis;
#else
  c.mode = Mode::Sliding;
#endif
  return c;
}
const Config config = makeConfig();
Detector detector(config);
WiFiServer server(80);
WiFiClient client;
String bootId;
char latest[1150] = "{\"status\":\"WARMING_UP\",\"sequence\":0}";
char response[1400], requestLine[160];
size_t responseLength = 0, sent = 0, lineLength = 0;
uint32_t clientStarted = 0;
int sendCapacity = 0;
bool readingLine = true;
uint16_t headerBytes = 0;
uint8_t headerTail = 0;

struct Sensor {
  uint8_t address;
  bool ready;
  bool waking;
  uint32_t retryAt;
};
void retrySensor(Sensor& sensor);
Sensor s1{S1, false, false, 0}, s2{S2, false, false, 0};
uint32_t seq = 0, sampleSeq = 0, nextSample = 0;
uint32_t overruns = 0, missedTotal = 0, errors1 = 0, errors2 = 0;
uint32_t rawDropped = 0, processingUs = 0;
bool rawLogging = false, telemetryPending = false, publishPending = false;

bool writeReg(uint8_t address, uint8_t reg, uint8_t value) {
  Wire.beginTransmission(address);
  Wire.write(reg); Wire.write(value);
  return Wire.endTransmission() == 0;
}
bool readRegs(uint8_t address, uint8_t reg, uint8_t* bytes, uint8_t len) {
  Wire.beginTransmission(address); Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(address, len) != len) return false;
  for (uint8_t i = 0; i < len; ++i) bytes[i] = Wire.read();
  return true;
}
bool readAccel(uint8_t address, int16_t* raw) {
  uint8_t bytes[6];
  if (!readRegs(address, 0x3B, bytes, 6)) return false;
  for (unsigned i = 0; i < 3; ++i)
    raw[i] = int16_t((uint16_t(bytes[2 * i]) << 8) | bytes[2 * i + 1]);
  return true;
}

// Retry without delay(): allow the sensor to wake before configuring registers.
void retrySensor(Sensor& sensor) {
  const uint32_t now = millis();
  if (sensor.ready || int32_t(now - sensor.retryAt) < 0) return;
  if (!sensor.waking) {
    uint8_t id;
    sensor.waking = readRegs(sensor.address, 0x75, &id, 1) && id == 0x70 &&
                    writeReg(sensor.address, 0x6B, 0x01);
    sensor.retryAt = now + (sensor.waking ? 100 : 2000);
    return;
  }
  sensor.ready = writeReg(sensor.address, 0x6C, 0x00) &&
                 writeReg(sensor.address, 0x1A, 0x03) &&
                 writeReg(sensor.address, 0x1B, 0x00) &&
                 writeReg(sensor.address, 0x1C, 0x08) &&
                 writeReg(sensor.address, 0x1D, 0x03) &&
                 writeReg(sensor.address, 0x19, 0x00);
  sensor.waking = false;
  sensor.retryAt = now + 2000;
}

void updateOutputs() {
  const Reading& r = detector.reading();
  const bool healthy = r.quality == Quality::Valid || r.quality == Quality::LowExcitation;
  const bool yellow = !healthy || r.state == State::Suspect;
  digitalWrite(PIN_LED_GREEN, healthy && !r.alarm && r.state != State::Suspect ? HIGH : LOW);
  digitalWrite(PIN_LED_YELLOW, yellow ? HIGH : LOW);
  digitalWrite(PIN_LED_RED, r.alarm ? HIGH : LOW);
  digitalWrite(PIN_BUZZER, r.state == State::Abnormal && (millis() % 500 < 250) ? HIGH : LOW);
}

const char* number(float value, char* buffer, size_t size) {
  if (!isfinite(value)) return "null";
  snprintf(buffer, size, "%.5f", double(value));
  return buffer;
}
const char* jsonBool(bool value) { return value ? "true" : "false"; }

void publish() {
  const Reading& r = detector.reading();
  char a[24], b[24], ratio[24], fs[24];
  number(r.a1, a, sizeof(a));
  number(r.a2, b, sizeof(b));
  const char* ra = number(r.ratio, ratio, sizeof(ratio));
  snprintf(latest, sizeof(latest),
    "{\"device_id\":\"RAILWAY_01\",\"boot_id\":\"%s\",\"sequence\":%lu,\"uptime_ms\":%lu,"
    "\"a1\":%s,\"a2\":%s,\"ratio\":%s,\"filtered_ratio\":%s,\"status\":\"%s\","
    "\"sensor1_ok\":%s,\"sensor2_ok\":%s,\"min_a1\":%.3f,\"threshold\":%.3f,"
    "\"filter_count\":%u,\"window_ms\":%lu,\"overruns\":%lu,"
    "\"firmware_version\":\"V1\",\"algorithm_version\":\"%s\","
    "\"sampling_rate_hz\":200,\"actual_sampling_rate_hz\":%s,"
    "\"window_size\":100,\"hop_size\":%u,\"overlap_percent\":%u,\"sample_count\":%u,"
    "\"raw_ratio\":%s,\"signal_quality\":\"%s\",\"min_a2\":%.3f,\"exit_threshold\":%.3f,"
    "\"abnormal_duration_ms\":%lu,\"recovery_duration_ms\":%lu,\"alarm_active\":%s,"
    "\"processing_time_us\":%lu,\"missed_samples_total\":%lu,\"i2c_errors_s1\":%lu,"
    "\"i2c_errors_s2\":%lu,\"raw_dropped\":%lu,\"free_heap\":%lu}",
    bootId.c_str(), (unsigned long)++seq, (unsigned long)millis(),
    isfinite(r.a1) ? a : "null", isfinite(r.a2) ? b : "null", ra, ra, name(r.state),
    jsonBool(s1.ready), jsonBool(s2.ready), double(config.minA1), double(config.enter),
    unsigned(r.evidence), (unsigned long)r.windowMs, (unsigned long)overruns,
    name(config.mode), number(r.fs, fs, sizeof(fs)), unsigned(config.hop()),
    unsigned(Window - config.hop()), unsigned(r.count),
    ra, name(r.quality), double(config.minA2),
    double(config.mode == Mode::Consecutive ? config.enter : config.exit),
    (unsigned long)r.abnormalMs, (unsigned long)r.recoveryMs, jsonBool(r.alarm),
    (unsigned long)processingUs, (unsigned long)missedTotal,
    (unsigned long)errors1, (unsigned long)errors2, (unsigned long)rawDropped,
    (unsigned long)ESP.getFreeHeap());
  overruns = 0;
  telemetryPending = !rawLogging;
}

// Raw stream: fixed 25-byte little-endian packets, CRC16-CCITT over payload.
// Sequence and time are unsigned 32-bit counters, flags: S1=1 S2=2 clip=4 timing=8.
uint16_t crc16(const uint8_t* data, size_t len) {
  uint16_t crc = 0xffff;
  while (len--) {
    crc ^= uint16_t(*data++) << 8;
    for (unsigned i = 0; i < 8; ++i) crc = (crc & 0x8000) ? (crc << 1) ^ 0x1021 : crc << 1;
  }
  return crc;
}
void put32(uint8_t* out, uint32_t n) {
  for (unsigned i = 0; i < 4; ++i) out[i] = n >> (8 * i);
}
void rawPacket(const Pair& p, uint8_t flags) {
  if (!rawLogging) return;
  uint8_t packet[25] = {0xA5, 0x5A};
  put32(packet + 2, sampleSeq);
  put32(packet + 6, p.timeUs);
  packet[10] = flags;
  for (unsigned i = 0; i < 6; ++i) {
    uint16_t x = uint16_t(p.raw[i]);
    packet[11 + 2 * i] = x;
    packet[12 + 2 * i] = x >> 8;
  }
  const uint16_t crc = crc16(packet + 2, 21);
  packet[23] = crc; packet[24] = crc >> 8;
  if (Serial.availableForWrite() >= int(sizeof(packet))) Serial.write(packet, sizeof(packet));
  else ++rawDropped;
}

void sampleDue() {
  uint32_t now = micros();
  const Deadline deadline = takeDeadline(now, nextSample);
  if (!deadline.due) return;
  sampleSeq += deadline.skipped + 1;
  missedTotal += deadline.skipped;
  bool timingBad = deadline.late;
  if (timingBad) ++overruns;

  Pair p{};
  p.timeUs = now;
  if (s1.ready && !readAccel(S1, p.raw)) {
    s1.ready = false; s1.retryAt = millis() + 2000; ++errors1;
  }
  if (s2.ready && !readAccel(S2, p.raw + 3)) {
    s2.ready = false; s2.retryAt = millis() + 2000; ++errors2;
  }
  const uint32_t processingStart = micros();
  if (int32_t(processingStart - nextSample) >= 0 && !timingBad) {
    timingBad = true;
    ++overruns;
  }
  uint8_t flags = (s1.ready ? 1 : 0) | (s2.ready ? 2 : 0) | (timingBad ? 8 : 0);
  for (int16_t x : p.raw) if (x >= 32700 || x <= -32700) flags |= 4;

  bool updated;
  if (!s1.ready || !s2.ready) updated = detector.invalidate(State::SensorError, Quality::SensorError);
  else if (flags & 4) updated = detector.invalidate(State::Clipped, Quality::Clipped);
  else if (timingBad) updated = detector.invalidate(State::Uncertain, Quality::TimingGap);
  else updated = detector.add(p);
  processingUs = micros() - processingStart;
  rawPacket(p, flags);
  if (updated) publishPending = true;
}

// A bounded HTTP step replaces the blocking request handler in the sample loop.
void prepareResponse() {
  const bool data = !strcmp(requestLine, "GET /api/data HTTP/1.1") ||
                    !strcmp(requestLine, "GET /api/data HTTP/1.0") ||
                    !strcmp(requestLine, "GET /api/health HTTP/1.1") ||
                    !strcmp(requestLine, "GET /api/health HTTP/1.0");
  const bool root = !strcmp(requestLine, "GET / HTTP/1.1") ||
                    !strcmp(requestLine, "GET / HTTP/1.0");
  const char* body = data ? latest : (root ? "Railway API: /api/data" : "Not found");
  int len = snprintf(response, sizeof(response),
    "HTTP/1.1 %s\r\nContent-Type: %s\r\nContent-Length: %u\r\n"
    "Cache-Control: no-store\r\nConnection: close\r\n\r\n%s",
    data || root ? "200 OK" : "404 Not Found", data ? "application/json" : "text/plain",
    unsigned(strlen(body)), body);
  responseLength = len > 0 && size_t(len) < sizeof(response) ? size_t(len) : 0;
  sent = 0;
}
void networkStep() {
  if (!client) {
    client = server.accept();
    if (!client) return;
    client.setNoDelay(true);
    client.setSync(false);
    client.setTimeout(1);
    sendCapacity = client.availableForWrite();
    clientStarted = millis();
    lineLength = headerBytes = 0;
    headerTail = 0;
    readingLine = true;
    responseLength = sent = 0;
  }
  if (millis() - clientStarted >= 800) {
    client.abort();
    return;
  }
  if (responseLength) {
    if (sent == responseLength) {
      // stop(0) actually waits for ACKs on ESP8266. Wait cooperatively for
      // the send buffer to drain, then use the bounded 1 ms close.
      if (client.availableForWrite() >= sendCapacity) client.stop(1);
      return;
    }
    const size_t chunk = min(size_t(128), responseLength - sent);
    if (client.availableForWrite() >= int(chunk))
      sent += client.write(reinterpret_cast<const uint8_t*>(response + sent), chunk);
    return;
  }
  for (unsigned i = 0; i < 64 && client.available(); ++i) {
    char c = char(client.read());
    if (++headerBytes > 2048) { client.abort(); return; }
    if (readingLine) {
      if (c == '\n') {
        requestLine[lineLength] = 0;
        readingLine = false;
      } else if (c != '\r') {
        if (lineLength + 1 >= sizeof(requestLine)) { client.abort(); return; }
        requestLine[lineLength++] = c;
      }
    }
    if (c == '\r' && (headerTail == 0 || headerTail == 2)) ++headerTail;
    else if (c == '\n' && (headerTail == 1 || headerTail == 3)) ++headerTail;
    else headerTail = 0;
    if (headerTail == 4) { prepareResponse(); return; }
  }
}
void serialStep() {
  // Commands r/s enable/disable raw capture. Skip serial output if TX is full.
  static char serialLine[sizeof(latest) + 2];
  static size_t offset = 0, length = 0;
  if (Serial.available()) {
    int c = Serial.read();
    if (c == 'r') { rawLogging = true; telemetryPending = false; offset = length = 0; }
    if (c == 's') rawLogging = false;
  }
  if (!rawLogging && (telemetryPending || length) && Serial.availableForWrite() > 0) {
    // JSON telemetry is available continuously over HTTP; UART emits chunks.
    if (!length) {
      length = snprintf(serialLine, sizeof(serialLine), "%s\n", latest);
      offset = 0;
      telemetryPending = false;
    }
    size_t count = min(size_t(Serial.availableForWrite()), length - offset);
    count = min(count, size_t(64));
    if (count) offset += Serial.write(reinterpret_cast<const uint8_t*>(serialLine + offset), count);
    if (offset == length) length = 0;
  }
}
void setup() {
  pinMode(PIN_LED_YELLOW, OUTPUT); pinMode(PIN_LED_RED, OUTPUT);
  pinMode(PIN_BUZZER, OUTPUT); pinMode(PIN_LED_GREEN, OUTPUT);
  updateOutputs();
  Serial.begin(115200);
  Wire.begin(D2, D1); Wire.setClock(100000); Wire.setClockStretchLimit(1000);
  bootId = String(ESP.getChipId(), HEX) + "-" + String(os_random(), HEX) + "-" + String(os_random(), HEX);
  WiFi.mode(WIFI_AP);
  IPAddress ip(192,168,4,1);
  WiFi.softAPConfig(ip, ip, IPAddress(255,255,255,0));
  const char* apPassword = "1234567812345678";
  if (!WiFi.softAP("Railway-IoT", apPassword)) Serial.println("AP ERROR");
  Serial.println("Wi-Fi SSID: Railway-IoT");
  Serial.print("Wi-Fi password: "); Serial.println(apPassword);
  server.begin();
  nextSample = micros() + PeriodUs;
}
void loop() {
  sampleDue();
  updateOutputs();
  if (publishPending && int32_t(nextSample - micros()) > 2200) {
    publishPending = false;
    publish();
  }
  if (int32_t(nextSample - micros()) > 2200) networkStep();
  if (int32_t(nextSample - micros()) > 1600) serialStep();
  if (int32_t(nextSample - micros()) > 3500) retrySensor(s1);
  if (int32_t(nextSample - micros()) > 3500) retrySensor(s2);
  yield();
}
