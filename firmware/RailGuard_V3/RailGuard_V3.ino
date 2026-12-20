#include <Wire.h>
#include <ESP8266WiFi.h>
#include <LittleFS.h>
extern "C" {
#include <user_interface.h>
}
#include "sampling.h"
#include "features.h"
#include "condition.h"
#include "decision.h"

using namespace rg;
constexpr uint8_t S1 = 0x68, S2 = 0x69;
constexpr uint8_t LED_SENSOR2 = D4;
constexpr uint8_t LED_SENSOR1 = D5;
constexpr uint8_t LED_WARNING = D6;
constexpr uint8_t BUZZER = D7;
constexpr uint8_t LED_SAFE = D8;
WiFiServer server(80);
WiFiClient client;
uint32_t bootToken, sequence = 0, nextSample, lastMicros, lastRetry = 0;
uint64_t uptimeUs = 0;
uint32_t drops = 0, serialDrops = 0, legacySeq = 0;
bool ready1 = false, ready2 = false;
Legacy legacy;
bool legacyDirty=false;
Sample ring[512];
uint16_t ringPos = 0;
FeatureProcessor dsp;
Baseline baseline;
Calibration calibration;
Condition condition;
Decision decision;
struct CsvImport {
  bool active = false;
  unsigned count = 0;
  float fs[30] = {};
  float values[MonitoredCount][30] = {};
};

CsvImport csvImport;
struct EdgeEvent {
  uint32_t id, boot, window, uptime, baselineGeneration;
  float ratio;
  char state[16], previous[16], reason[32], model[32];
};
struct EdgeJournal {
  uint32_t magic=0x52474532, generation=0, counter=0;
  uint16_t count=0, write=0;
  EdgeEvent entries[16]{};
  uint16_t crc=0;
};
EdgeJournal journal;
const char* lastDurableState = "";
bool journalDirty=false, journalBuild=false;
unsigned journalIndex=0;
String eventJson="{}";
const char* previousState = "UNKNOWN";
bool fsReady = false;
bool storageInitPending=false;
uint16_t windowSamples = 0;
uint16_t windowStart = 0;
uint32_t windowSeq = 0, dspMissed = 0, dspStarted = 0, dspElapsed = 0, dspCpu = 0;
uint32_t maxLateness=0,maxReadUs=0,timingRejected=0;
String spectrumJson = "{}";
bool waveValid=false;
uint16_t publishedWaveStart=0;
uint32_t publishedWaveSeq=0;
float publishedWaveFs=NAN;
uint8_t serializeStage = 0;
unsigned serializeIndex = 0;
String bootId, legacyJson = "{}", frameJson = "{}";
String frameBuilding;
String request, response;
size_t sent = 0;
uint32_t clientSince = 0;

void updateIndicators() {
  bool sensor1Error=!ready1;
  bool sensor2Error=!ready2;
  bool warning=!strcmp(decision.state,"WARNING") || !strcmp(decision.state,"CRITICAL");
  bool safe=ready1 && ready2 && baseline.valid() && !calibration.running() && !strcmp(decision.state,"NORMAL");
  digitalWrite(LED_SENSOR1,sensor1Error?HIGH:LOW);
  digitalWrite(LED_SENSOR2,sensor2Error?HIGH:LOW);
  digitalWrite(LED_WARNING,warning?HIGH:LOW);
  digitalWrite(BUZZER,warning?HIGH:LOW);
  digitalWrite(LED_SAFE,safe?HIGH:LOW);
}

bool writeReg(uint8_t addr, uint8_t reg, uint8_t val) {
  Wire.beginTransmission(addr); Wire.write(reg); Wire.write(val);
  return Wire.endTransmission() == 0;
}
bool readRegs(uint8_t addr, uint8_t reg, uint8_t* buf, uint8_t len) {
  Wire.beginTransmission(addr); Wire.write(reg);
  if (Wire.endTransmission(false) != 0 || Wire.requestFrom(addr, len) != len) return false;
  for (uint8_t i = 0; i < len; ++i) buf[i] = Wire.read();
  return true;
}
bool initMPU(uint8_t addr) {
  uint8_t id;
  return readRegs(addr, 0x75, &id, 1) && id == 0x70 &&
    writeReg(addr, 0x6B, 0x01) && writeReg(addr, 0x6C, 0) &&
    writeReg(addr, 0x1A, 0x03) && writeReg(addr, 0x1B, 0) &&
    writeReg(addr, 0x1C, 0x10) && writeReg(addr, 0x1D, 0x02) &&
    writeReg(addr, 0x19, 0x00);
}
bool readAccel(uint8_t addr, int16_t* raw) {
  uint8_t b[6];
  if (!readRegs(addr, 0x3B, b, 6)) return false;
  for (int k = 0; k < 3; ++k) raw[k] = int16_t((uint16_t(b[k*2]) << 8) | b[k*2+1]);
  return true;
}
String num(float x, int precision = 5) { return isfinite(x) ? String(x, precision) : String("null"); }
const char* jsonBool(bool b) { return b ? "true" : "false"; }
String jsonString(const char* s) {
  String out = "\"";
  while (*s) {
    if (*s == '"' || *s == '\\') out += '\\';
    if (uint8_t(*s) >= 32) out += *s;
    ++s;
  }
  return out + "\"";
}
String baselineId() { return baseline.valid() ? "\"base-"+String(baseline.generation)+"\"" : "null"; }
bool readBaseline(int slot, Baseline& value) {
  if (!fsReady) return false;
  File file = LittleFS.open(slot ? "/baseline1.bin" : "/baseline0.bin","r");
  if (!file || file.size()!=sizeof(value) || file.read(reinterpret_cast<uint8_t*>(&value),sizeof(value))!=sizeof(value)) return false;
  return value.valid() && value.crc == crc16(reinterpret_cast<const uint8_t*>(&value),offsetof(Baseline,crc));
}
bool saveBaseline(Baseline value) {
  if (!fsReady) return false;
  value.crc = crc16(reinterpret_cast<const uint8_t*>(&value),offsetof(Baseline,crc));
  File file = LittleFS.open(value.generation%2 ? "/baseline1.bin" : "/baseline0.bin","w");
  if (!file) return false;
  bool ok = file.write(reinterpret_cast<const uint8_t*>(&value),sizeof(value)) == sizeof(value);
  file.close();
  Baseline check;
  if (!ok || !readBaseline(value.generation%2,check) || check.generation != value.generation) return false;
  baseline = check; condition.reset(); return true;
}
bool readJournal(int slot, EdgeJournal& value) {
  if(!fsReady)return false;
  File f=LittleFS.open(slot?"/events1.bin":"/events0.bin","r");
  if(!f||f.size()!=sizeof(value)||f.read(reinterpret_cast<uint8_t*>(&value),sizeof(value))!=sizeof(value))return false;
  return value.magic==0x52474532 && value.count<=16 && value.write<16 &&
    value.crc==crc16(reinterpret_cast<const uint8_t*>(&value),offsetof(EdgeJournal,crc));
}
void loadJournal() {
  EdgeJournal candidate;
  if(readJournal(0,candidate))journal=candidate;
  if(readJournal(1,candidate)&&candidate.generation>journal.generation)journal=candidate;
  journalBuild=true; journalIndex=0;
}
void saveJournal() {
  journalDirty=false;
  if(!fsReady)return;
  ++journal.generation;
  journal.crc=crc16(reinterpret_cast<const uint8_t*>(&journal),offsetof(EdgeJournal,crc));
  File f=LittleFS.open(journal.generation%2?"/events1.bin":"/events0.bin","w");
  if(!f || f.write(reinterpret_cast<const uint8_t*>(&journal),sizeof(journal))!=sizeof(journal)) {
    --journal.generation;
  }
  if(f)f.close();
}
void addEdgeEvent(const Features& f) {
  EdgeEvent& event=journal.entries[journal.write];
  event={};event.id=++journal.counter;event.boot=bootToken;event.window=windowSeq;
  event.uptime=millis();event.baselineGeneration=baseline.generation;event.ratio=f.values[2];
  strncpy(event.state,decision.state,sizeof(event.state)-1);
  strncpy(event.previous,previousState,sizeof(event.previous)-1);
  strncpy(event.reason,decision.primary,sizeof(event.reason)-1);
  strncpy(event.model,modelId(),sizeof(event.model)-1);
  journal.write=(journal.write+1)%16;if(journal.count<16)++journal.count;
  previousState=decision.state;
  // Persist meaningful condition changes, not sampling gaps caused by flash writes.
  bool durable=strcmp(decision.state,"UNKNOWN")!=0 || !strcmp(decision.primary,"LOW_EXCITATION") ||
    !strcmp(decision.primary,"SATURATION") || !strcmp(decision.primary,"CONTEXT_MISMATCH");
  if(durable && strcmp(lastDurableState,decision.state)) {
    lastDurableState=decision.state;journalDirty=true;
  }
  journalBuild=true;journalIndex=0;
}
void journalStep() {
  if(!journalBuild)return;
  if(journalIndex==0)eventJson="{\"boot_id\":\""+bootId+"\",\"event_counter\":"+String(journal.counter)+",\"events\":[";
  if(journalIndex<journal.count) {
    const EdgeEvent& e=journal.entries[(journal.write+16-journal.count+journalIndex)%16];
    if(journalIndex++)eventJson+=',';
    eventJson+="{\"id\":"+String(e.id)+",\"boot_id\":\""+String(ESP.getChipId(),HEX)+"-"+String(e.boot,HEX)+
      "\",\"seq\":"+String(e.window)+",\"uptime_ms\":"+String(e.uptime)+",\"state\":"+jsonString(e.state)+
      ",\"previous\":"+jsonString(e.previous)+",\"reason\":"+jsonString(e.reason)+",\"ratio\":"+num(e.ratio)+
      ",\"baseline_generation\":"+String(e.baselineGeneration)+",\"model_id\":"+jsonString(e.model)+"}";
  }
  if(journalIndex==journal.count) {eventJson+="]}";journalBuild=false;}
}
String calibrationJson() {
  return "{\"id\":"+baselineId()+",\"valid\":"+jsonBool(baseline.valid())+
    ",\"center\":"+num(baseline.center)+",\"mad\":"+num(baseline.mad)+",\"rms1\":"+num(baseline.rms)+
    ",\"fs\":"+num(baseline.fs,2)+",\"rms_mad\":"+num(baseline.rmsMad)+",\"feature_schema\":\""+FeatureSchema+
    "\",\"firmware\":\"RailGuard V3\",\"context\":"+jsonString(baseline.context)+
    ",\"job_id\":"+String(calibration.job)+",\"state\":\""+calibration.state+"\",\"collected\":"+String(calibration.count)+
    ",\"target\":"+String(CalibrationWindows)+",\"reason\":\""+calibration.reason+"\",\"storage_ready\":"+jsonBool(fsReady)+"}";
}
bool parseCsvRow(const String& body) {
  if (!csvImport.active || csvImport.count >= 30) return false;
  if (body.length() == 0 || body.length() >= 512) return false;

  char buffer[512];
  body.toCharArray(buffer, sizeof(buffer));

  char* savePtr = nullptr;
  char* token = strtok_r(buffer, ",", &savePtr);
  double columns[26];
  unsigned count = 0;

  while (token && count < 26) {
    char* endPtr = nullptr;
    double value = strtod(token, &endPtr);

    while (*endPtr == ' ' || *endPtr == '\r' || *endPtr == '\n') ++endPtr;

    if (endPtr == token || *endPtr != 0 || !isfinite(value)) return false;

    columns[count++] = value;
    token = strtok_r(nullptr, ",", &savePtr);
  }

  if (count != 26 || token != nullptr) return false;
  if (columns[1] != 1) return false;
  if (columns[2] < 180 || columns[2] > 220) return false;

  unsigned row = csvImport.count;

  csvImport.fs[row] = columns[2];

  for (unsigned i = 0; i < MonitoredCount; ++i) {
    unsigned feature = MonitoredFeatures[i];
    double value = columns[3 + feature];

    if (!isfinite(value)) return false;

    csvImport.values[i][row] = float(value);
  }

  ++csvImport.count;
  return true;
}

bool buildCsvBaseline(Baseline& candidate) {
  if (!csvImport.active || csvImport.count != 30) return false;

  candidate = Baseline();
  candidate.generation = baseline.generation + 1;
  candidate.context[0] = 0;
  strncpy(candidate.context, "motor_normal_csv",
          sizeof(candidate.context) - 1);

  candidate.fs = 0;
  candidate.rms = 0;
  candidate.center = 0;

  for (unsigned i = 0; i < 30; ++i) {
    candidate.fs += csvImport.fs[i] / 30.0f;
    candidate.rms += csvImport.values[0][i] / 30.0f;
    candidate.center += csvImport.values[2][i] / 30.0f;
  }

  candidate.mad = 0;
  candidate.rmsMad = 0;

  for (unsigned i = 0; i < 30; ++i) {
    candidate.mad += fabsf(csvImport.values[2][i] - candidate.center) / 30.0f;
    candidate.rmsMad += fabsf(csvImport.values[0][i] - candidate.rms) / 30.0f;
  }

  for (unsigned j = 0; j < MonitoredCount; ++j) {
    unsigned feature = MonitoredFeatures[j];

    candidate.featureCenter[feature] = 0;
    for (unsigned i = 0; i < 30; ++i) {
      candidate.featureCenter[feature] += csvImport.values[j][i] / 30.0f;
    }

    candidate.featureMad[feature] = 0;
    for (unsigned i = 0; i < 30; ++i) {
      candidate.featureMad[feature] +=
        fabsf(csvImport.values[j][i] - candidate.featureCenter[feature]) / 30.0f;
    }
  }

  return candidate.valid();
}
void publishLegacy() {
  legacyJson = "{\"device_id\":\"RAILWAY_01\",\"boot_id\":\"" + bootId +
    "\",\"sequence\":" + String(++legacySeq) + ",\"uptime_ms\":" + String(millis()) +
    ",\"a1\":" + num(legacy.a1) + ",\"a2\":" + num(legacy.a2) +
    ",\"ratio\":" + num(legacy.ratio) + ",\"filtered_ratio\":" + num(legacy.filtered) +
    ",\"status\":\"" + legacy.status + "\",\"sensor1_ok\":" + jsonBool(ready1) +
    ",\"sensor2_ok\":" + jsonBool(ready2) + ",\"min_a1\":0.30,\"threshold\":0.45" +
    ",\"filter_count\":" + String(legacy.filterCount) + ",\"window_ms\":500,\"overruns\":" + String(drops) + "}";
}
void rawSerial(const Sample& sample) {
  RawFrame frame{};
  frame.magic = 0x4752; frame.boot = bootToken; frame.sequence = sample.seq; frame.t_us = sample.t_us;
  memcpy(frame.raw, sample.raw, sizeof(frame.raw)); frame.flags = sample.flags;
  frame.crc = crc16(reinterpret_cast<const uint8_t*>(&frame), sizeof(frame) - 2);
  if (Serial.availableForWrite() >= int(sizeof(frame))) Serial.write(reinterpret_cast<const uint8_t*>(&frame), sizeof(frame));
  else ++serialDrops;
}
void onSample(const Sample& sample) {
  ring[ringPos] = sample; ringPos = (ringPos + 1) % 512;
  if (legacy.add(sample)) legacyDirty=true;
  rawSerial(sample);
  if (++windowSamples == Window) {
    windowSamples = 0;
    if (dsp.busy() || serializeStage) {
      ++dspMissed;
      // The previous window starts being overwritten after this boundary.
      // Abort outstanding work instead of publishing a mixed-window spectrum.
      dsp.cancel();serializeStage=0;frameBuilding="";spectrumJson="{}";waveValid=false;
    }
    else {
      windowStart = (ringPos + 512 - Window) % 512;
      dsp.begin(ring,windowStart); dspStarted = micros();dspCpu=0;
    }
  }
}
void publishFeatures() {
  const Features& f = dsp.result;
  dspElapsed = micros() - dspStarted;
  ++windowSeq;
  Baseline candidate;
  if (calibration.add(f,candidate,baseline.generation+1)) {
    // Flash is written only for explicit calibration. Any resulting timing gap
    // is detected by sampleDue and rejected by the next feature window.
    if (saveBaseline(candidate)) calibration.state = "SUCCESS";
    else calibration.fail("STORAGE_ERROR");
  }
  condition.update(f,baseline,calibration.running());
  decision.update(f,baseline,condition,legacy,calibration.running());
  updateIndicators();
  if (strcmp(previousState,decision.state))addEdgeEvent(f);
  frameBuilding = "{\"node_id\":\"J-001\",\"boot_id\":\"" + bootId + "\",\"seq\":" + String(windowSeq) +
    ",\"sample_seq\":" + String(f.seq) + ",\"uptime_ms\":" + String(millis()) +
    ",\"firmware\":\"RailGuard V3\",\"feature_schema\":\"" + FeatureSchema +
    "\",\"measurement_state\":\""+decision.state+"\",\"mode\":\""+(modelAvailable()?"FULL":"DEGRADED")+
    "\",\"quality\":{\"valid\":" + jsonBool(f.valid) +
    ",\"sample_rate_hz\":" + num(f.fs,2) + ",\"samples_dropped\":" + String(drops) +
    ",\"serial_dropped\":" + String(serialDrops) + ",\"dsp_missed\":" + String(dspMissed) +
    ",\"max_lateness_us\":" + String(maxLateness)+",\"max_read_us\":"+String(maxReadUs)+
    ",\"timing_rejected\":"+String(timingRejected)+
    ",\"sensor1_ok\":" + jsonBool(f.flags & S1Ok) + ",\"sensor2_ok\":" + jsonBool(f.flags & S2Ok) +
    ",\"reason\":\"" + f.reason + "\"},\"metrics\":{";
  serializeStage=1;serializeIndex=0;
}
void finishFrame() {
  frameBuilding += ",\"ewma\":"+num(condition.ewma)+",\"deviation\":"+num(condition.deviation)+",\"anomaly_score\":"+num(condition.deviation)+
    ",\"health_index\":"+num(condition.health,2)+"},\"v1\":{\"status\":\""+String(legacy.status)+"\",\"ratio\":"+num(legacy.filtered)+
    ",\"threshold\":0.45},\"model\":{\"available\":"+jsonBool(modelAvailable())+",\"id\":"+jsonString(modelId())+
    ",\"state\":"+jsonString(decision.prediction)+",\"score\":null},\"calibration\":"+calibrationJson()+",\"reason_codes\":[";
  for(unsigned i=0;i<decision.reasonCount;++i) { if(i) frameBuilding+=','; frameBuilding+=jsonString(decision.reasons[i]); }
  frameBuilding += "],\"heap_free\":"+String(ESP.getFreeHeap())+",\"dsp_elapsed_us\":"+String(dspElapsed)+
    ",\"dsp_cpu_us\":"+String(dspCpu)+",\"event_counter\":"+String(journal.counter)+"}";
  frameJson=std::move(frameBuilding);
  waveValid=dsp.result.valid;publishedWaveStart=windowStart;publishedWaveSeq=windowSeq;publishedWaveFs=dsp.result.fs;
}
// Serialize in short steps, using the protected ring window instead of extra
// waveform and spectrum buffers. Frame sequence is published last.
void serializeStep() {
  if (!serializeStage) return;
  if(serializeStage==1) {
    for(int n=0;n<4&&serializeIndex<FeatureCount;++n,++serializeIndex) {
      if(serializeIndex)frameBuilding+=',';
      frameBuilding+="\""+String(FeatureNames[serializeIndex])+"\":"+num(dsp.result.values[serializeIndex],7);
    }
    if(serializeIndex<FeatureCount)return;
    if(!dsp.result.valid){spectrumJson="{}";finishFrame();serializeStage=0;return;}
    spectrumJson="{\"seq\":"+String(windowSeq)+",\"fs\":"+num(dsp.result.fs,3)+",\"power_s1\":[";
    serializeStage=2;serializeIndex=0;return;
  }
  if (serializeStage <= 3) {
    for (int n=0;n<8 && serializeIndex<Bins;++n,++serializeIndex) {
      if (serializeIndex) spectrumJson += ',';
      spectrumJson += num(dsp.result.power[serializeStage-2][serializeIndex],7);
    }
    if (serializeIndex != Bins) return;
    serializeIndex = 0;
    if (serializeStage++ == 2) spectrumJson += "],\"power_s2\":[";
    else {spectrumJson += "]}";finishFrame();serializeStage=0;}
  }
}
void sampleDue() {
  uint32_t now = micros();

  if (int32_t(now - nextSample) < 0) return;

  uint32_t late = now - nextSample;
  uint32_t skipped = late / PeriodUs;

  drops += skipped;
  sequence += skipped;
  nextSample += (skipped + 1) * PeriodUs;

  uptimeUs += uint32_t(now - lastMicros);
  lastMicros = now;

  Sample sample{};
  sample.t_us = uptimeUs;
  sample.seq = ++sequence;

  if (late > 1500 || skipped) {
    sample.flags = Timing;
    ++timingRejected;
  } else {
    if (ready1 && !readAccel(S1, sample.raw)) ready1 = false;
    if (ready2 && !readAccel(S2, sample.raw + 3)) ready2 = false;

    sample.flags = (ready1 ? S1Ok : 0) |
                   (ready2 ? S2Ok : 0);

    for (int16_t value : sample.raw) {
      if (value >= 32700 || value <= -32700)
        sample.flags |= Clipped;
    }
  }

  maxLateness = max(maxLateness, late);
  maxReadUs = max(maxReadUs, uint32_t(micros() - now));

  onSample(sample);
  updateIndicators();
}
// One connection at a time. Read/write small chunks only between sample deadlines.
void reply(const String& body, int status = 200) {
  response = "HTTP/1.1 " + String(status) + (status == 200 ? " OK" : " Error") +
    "\r\nContent-Type: application/json\r\nCache-Control: no-store\r\nConnection: close\r\nContent-Length: " +
    String(body.length()) + "\r\n\r\n" + body;
  sent = 0;
}
void replyWave() {
  if(!waveValid||dsp.busy()||serializeStage) {reply("{}",404);return;}
  constexpr unsigned bytes=8+Window*6*sizeof(int16_t);
  response="HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\nCache-Control: no-store\r\nConnection: close\r\nContent-Length: "+String(bytes)+"\r\n\r\n";
  if(!response.reserve(response.length()+bytes)) {reply("{\"error\":\"Low heap\"}",503);return;}
  response.concat(reinterpret_cast<const char*>(&publishedWaveSeq),4);
  response.concat(reinterpret_cast<const char*>(&publishedWaveFs),4);
  for(unsigned i=0;i<Window;++i)response.concat(reinterpret_cast<const char*>(ring[(publishedWaveStart+i)%512].raw),12);
  sent=0;
}
void routeRequest() {
  if (request.startsWith("GET /api/data ") || request.startsWith("GET /api/health ")) reply(legacyJson);
  else if (request.startsWith("GET /api/v2/frame ")) reply(frameJson);
  else if (request.startsWith("GET /api/v2/spectrum ")) reply(serializeStage?String("{}"):spectrumJson);
  else if (request.startsWith("GET /api/v2/window ")) replyWave();
  else if (request.startsWith("GET /api/v2/events ")) reply(journalBuild?String("{}"):eventJson);
  else if (request.startsWith("GET /api/v2/calibration/status ")) reply(calibrationJson());
  else if (request.startsWith("POST /api/v2/storage/init ")) {
    if(fsReady||storageInitPending||calibration.running()||!request.endsWith("INITIALIZE"))
      reply("{\"error\":\"Storage initialization unavailable\"}",400);
    else {storageInitPending=true;calibration.state="STORAGE_INITIALIZING";reply(calibrationJson());}
  }
  else if (request.startsWith("POST /api/v2/calibration/start ")) {
    String context = request.substring(request.indexOf("\r\n\r\n")+4); context.trim();
    if (calibration.running() || !fsReady || context.length()<1 || context.length()>63)
      reply("{\"error\":\"Calibration requires valid vibration, storage and motor context; no active job\"}",400);
    else { calibration.start(context.c_str()); reply(calibrationJson()); }
  } else if (request.startsWith("POST /api/v2/calibration/rollback ")) {
    Baseline previous;
    if (calibration.running() || !baseline.valid() || !readBaseline(1-baseline.generation%2,previous))
      reply("{\"error\":\"Previous baseline unavailable\"}",400);
    else { previous.generation = baseline.generation+1; if(saveBaseline(previous)) reply(calibrationJson());
           else reply("{\"error\":\"Storage error\"}",400); }
  }
    else if (request.startsWith("POST /api/v2/csv/start ")) {
    String body = request.substring(request.indexOf("\r\n\r\n") + 4);
    body.trim();

    if (!fsReady || calibration.running() || body != FeatureSchema) {
      reply("{\"error\":\"CSV import unavailable or schema mismatch\"}", 400);
    } else {
      csvImport = CsvImport();
      csvImport.active = true;
      calibration.state = "CSV_IMPORTING";
      calibration.reason = "";
      calibration.count = 0;
      reply("{\"active\":true,\"target\":30,\"feature_schema\":\"" +
            String(FeatureSchema) + "\"}");
    }
  }
  else if (request.startsWith("POST /api/v2/csv/row ")) {
    String body = request.substring(request.indexOf("\r\n\r\n") + 4);

    if (!csvImport.active) {
      reply("{\"error\":\"No active CSV import\"}", 400);
    } else if (!parseCsvRow(body)) {
      reply("{\"error\":\"Invalid CSV row\",\"collected\":" +
            String(csvImport.count) + "}", 400);
    } else {
      reply("{\"accepted\":true,\"collected\":" +
            String(csvImport.count) + ",\"target\":30}");
    }
  }
  else if (request.startsWith("POST /api/v2/csv/commit ")) {
    Baseline candidate;

    if (!csvImport.active || csvImport.count != 30) {
      reply("{\"error\":\"Exactly 30 valid rows are required\",\"collected\":" +
            String(csvImport.count) + "}", 400);
    } else if (!buildCsvBaseline(candidate)) {
      csvImport.active = false;
      calibration.state = "FAILED";
      calibration.reason = "INVALID_BASELINE";
      reply("{\"error\":\"Invalid baseline\"}", 400);
    } else if (!saveBaseline(candidate)) {
      csvImport.active = false;
      calibration.state = "FAILED";
      calibration.reason = "STORAGE_ERROR";
      reply("{\"error\":\"Storage error\"}", 500);
    } else {
      csvImport.active = false;
      calibration.state = "SUCCESS";
      calibration.reason = "";
      calibration.count = 30;
      reply(calibrationJson());
    }
  }
  else reply("{\"error\":\"Not found\"}", 404);
}
void networkStep() {
  if (!client) {
    client = server.accept();
    if (!client) return;
    client.setSync(false); client.setNoDelay(true); client.setTimeout(2);
    request = ""; response = ""; sent = 0; clientSince = millis();
  }
  if (millis() - clientSince > 1500) { client.abort(); client = WiFiClient(); return; }
  if (response.length()) {
    int room = client.availableForWrite();
    if (room > 0 && sent < response.length()) {
      size_t n = min(size_t(room), min(size_t(256), response.length() - sent));
      sent += client.write(reinterpret_cast<const uint8_t*>(response.c_str()) + sent, n);
    }
    if (sent == response.length()) { client.stop(1); client = WiFiClient(); }
    return;
  }
  for (int i = 0; i < 64 && client.available(); ++i) {
    request += char(client.read());
    if (request.length() > 1536) { reply("{\"error\":\"Request too large\"}", 400); break; }
    int header = request.indexOf("\r\n\r\n");
    if (header < 0) continue;
    if (request.startsWith("POST ")) {
      String headers = request.substring(0,header); headers.toLowerCase();
      int lengthAt = headers.indexOf("content-length:");
      int length = lengthAt < 0 ? 0 : headers.substring(lengthAt+15).toInt();
      if (length < 0 || length > 512) { reply("{\"error\":\"Body too large\"}",400); break; }
      if (request.length() < unsigned(header+4+length)) continue;
    }
    routeRequest(); break;
  }
}
void setup() {
  pinMode(LED_SENSOR2,OUTPUT);
  pinMode(LED_SENSOR1,OUTPUT);
  pinMode(LED_WARNING,OUTPUT);
  pinMode(BUZZER,OUTPUT);
  pinMode(LED_SAFE,OUTPUT);
  digitalWrite(LED_SENSOR2,HIGH);
  digitalWrite(LED_SENSOR1,LOW);
  digitalWrite(LED_WARNING,LOW);
  digitalWrite(BUZZER,LOW);
  digitalWrite(LED_SAFE,LOW);
  Serial.begin(115200);
  Wire.begin(D2, D1); Wire.setClock(400000); Wire.setClockStretchLimit(1000);
  bootToken = os_random(); bootId = String(ESP.getChipId(), HEX) + "-" + String(bootToken, HEX);
  WiFi.mode(WIFI_AP);
  IPAddress ip(192,168,4,1); WiFi.softAPConfig(ip,ip,IPAddress(255,255,255,0));
  const char* password = "1234567812345678";
  WiFi.softAP("Railway-IoT", password);
  Serial.println("RailGuard V3");
  Serial.println("Wi-Fi SSID: Railway-IoT");
  Serial.println("Wi-Fi password: 1234567812345678");
  ready1 = initMPU(S1); ready2 = initMPU(S2);
  delay(100);
  LittleFSConfig cfg; cfg.setAutoFormat(false); LittleFS.setConfig(cfg); fsReady = LittleFS.begin();
  Baseline a,b;
  if (readBaseline(0,a)) baseline=a;
  if (readBaseline(1,b) && b.generation>baseline.generation) baseline=b;
  loadJournal();
  dsp.init(); server.begin(); request.reserve(2048); legacyJson.reserve(512); frameJson.reserve(2200);
  lastMicros = micros(); nextSample = lastMicros + PeriodUs;
  updateIndicators();
}
void loop() {
  sampleDue();
  if (legacyDirty && int32_t(nextSample-micros())>2200) {legacyDirty=false;publishLegacy();}
  if (int32_t(nextSample - micros()) > 2000 && dsp.busy()) {
    uint32_t started=micros();bool done=dsp.step();dspCpu+=micros()-started;
    if(done)publishFeatures();
  }
  if (int32_t(nextSample - micros()) > 2000) serializeStep();
  if (int32_t(nextSample - micros()) > 2000) journalStep();
  if (int32_t(nextSample - micros()) > 2000) networkStep();
  if(storageInitPending&&!client) {
    storageInitPending=false;
    fsReady=LittleFS.format()&&LittleFS.begin();
    if(fsReady){calibration.state="IDLE";calibration.reason="";journalDirty=true;}
    else calibration.fail("STORAGE_ERROR");
  }
  if (journalDirty && !dsp.busy() && !serializeStage && int32_t(nextSample-micros())>3000)saveJournal();
  if ((!ready1 || !ready2) && millis() - lastRetry > 2000 && int32_t(nextSample - micros()) > 3000) {
    lastRetry = millis();
    static bool retryFirst=false;retryFirst=!retryFirst;
    if (!ready1 && (ready2||retryFirst)) ready1 = initMPU(S1);
    else if (!ready2) ready2 = initMPU(S2);
  }
  yield();
}
