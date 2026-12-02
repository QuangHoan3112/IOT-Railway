#include <Wire.h>
#include <math.h>
#include <ESP8266WiFi.h>
#include <ESP8266WebServer.h>
extern "C" {
#include <user_interface.h>
}

const uint8_t S1 = 0x68, S2 = 0x69;
const int N = 100;
const uint32_t INTERVAL_US = 5000; // 200 Hz target
const float SCALE = 9.80665f / 8192.0f; // +/-4g
const float MIN_A1 = 0.30f; // provisional, m/s^2
uint32_t seq = 0;

bool writeReg(uint8_t addr, uint8_t reg, uint8_t value) {
  Wire.beginTransmission(addr);
  Wire.write(reg); Wire.write(value);
  return Wire.endTransmission() == 0;
}
bool readRegs(uint8_t addr, uint8_t reg, uint8_t *buf, uint8_t len) {
  Wire.beginTransmission(addr); Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(addr, len) != len) return false;
  for (uint8_t i = 0; i < len; i++) buf[i] = Wire.read();
  return true;
}
bool initMPU(uint8_t addr) {
  uint8_t id;
  if (!readRegs(addr, 0x75, &id, 1) || id != 0x70) return false;
  if (!writeReg(addr, 0x6B, 0x01)) return false;
  delay(100);
  return writeReg(addr, 0x6C, 0x00) &&
         writeReg(addr, 0x1A, 0x03) &&
         writeReg(addr, 0x1B, 0x00) &&
         writeReg(addr, 0x1C, 0x08) &&
         writeReg(addr, 0x1D, 0x03) && // accel DLPF 41 Hz
         writeReg(addr, 0x19, 0x00);
}
struct RMS {
  int n = 0;
  float mean[3] = {0, 0, 0}, m2[3] = {0, 0, 0};
  bool clipped = false;
  void add(const int16_t raw[3]) {
    ++n;
    for (int k = 0; k < 3; k++) {
      if (raw[k] >= 32700 || raw[k] <= -32700) clipped = true;
      float x = raw[k] * SCALE;
      float d = x - mean[k];
      mean[k] += d / n;
      m2[k] += d * (x - mean[k]);
    }
  }
  float value() const {
    return n ? sqrtf(fmaxf(0.0f, (m2[0]+m2[1]+m2[2])/n)) : 0.0f;
  }
};
bool readAccel(uint8_t addr, int16_t raw[3]) {
  uint8_t b[6];
  if (!readRegs(addr, 0x3B, b, 6)) return false;
  for (int k=0; k<3; k++) raw[k] = (int16_t)(((uint16_t)b[2*k]<<8) | b[2*k+1]);
  return true;
}

const float R_LIMIT = 0.45f;
ESP8266WebServer server(80);
String bootId, latest="{\"status\":\"WARMING_UP\",\"sequence\":0}";
bool ready1=false, ready2=false;
float ratios[5];
uint8_t count=0, pos=0;
uint32_t lastInit=0;
void resetFilter() { count=0; pos=0; }
float median5() {
  float x[5]; for (int i=0;i<5;i++) x[i]=ratios[i];
  for(int i=1;i<5;i++) for(int j=i;j>0 && x[j]<x[j-1];j--) {float t=x[j]; x[j]=x[j-1]; x[j-1]=t;}
  return x[2];
}
String number(float x) { return isfinite(x) ? String(x, 4) : String("null"); }
void publish(float a, float b, float r, float filtered, const char* status, bool ok1, bool ok2, uint32_t elapsed, int overruns) {
  ++seq;
  latest="{\"device_id\":\"RAILWAY_01\",\"boot_id\":\""+bootId+"\",\"sequence\":"+String(seq)+
    ",\"uptime_ms\":"+String(millis())+",\"a1\":"+number(a)+",\"a2\":"+number(b)+",\"ratio\":"+number(r)+
    ",\"filtered_ratio\":"+number(filtered)+",\"status\":\""+String(status)+"\",\"sensor1_ok\":"+(ok1?"true":"false")+
    ",\"sensor2_ok\":"+(ok2?"true":"false")+",\"min_a1\":"+String(MIN_A1,2)+",\"threshold\":"+String(R_LIMIT,2)+
    ",\"filter_count\":"+String(count)+",\"window_ms\":"+String(elapsed)+",\"overruns\":"+String(overruns)+"}";
  Serial.println(latest);
}
void setup() {
  Serial.begin(115200);
  Wire.begin(D2,D1); Wire.setClock(100000);
  bootId=String(ESP.getChipId(),HEX)+"-"+String(os_random(),HEX)+"-"+String(os_random(),HEX);
  WiFi.mode(WIFI_AP);
  IPAddress ip(192,168,4,1);
  WiFi.softAPConfig(ip,ip,IPAddress(255,255,255,0));
  char apPassword[17];
  const char* hexDigits = "0123456789abcdef";
  const uint32_t keyHigh = os_random(), keyLow = os_random();
  for (int i=0; i<8; i++) {
    apPassword[i] = hexDigits[(keyHigh >> (28-4*i)) & 0x0f];
    apPassword[i+8] = hexDigits[(keyLow >> (28-4*i)) & 0x0f];
  }
  apPassword[16] = '\0';
  if (!WiFi.softAP("Railway-IoT",apPassword)) Serial.println("AP ERROR");
  Serial.println("Wi-Fi SSID: Railway-IoT");
  Serial.print("Wi-Fi password: "); Serial.println(apPassword);
  server.on("/",HTTP_GET,[](){server.send(200,"text/plain","Railway API: /api/data");});
  server.on("/api/data",HTTP_GET,[](){server.sendHeader("Cache-Control","no-store");server.send(200,"application/json",latest);});
  server.on("/api/health",HTTP_GET,[](){server.send(200,"application/json",latest);});
  server.begin();
  Serial.print("API: http://"); Serial.print(WiFi.softAPIP()); Serial.println("/api/data");
  ready1=initMPU(S1); ready2=initMPU(S2); lastInit=millis();
}
void loop() {
  server.handleClient();
  if (!ready1 || !ready2) {
    resetFilter();
    if (millis()-lastInit>=2000) {
      if(!ready1) ready1=initMPU(S1);
      if(!ready2) ready2=initMPU(S2);
      lastInit=millis();
    }
    if (!ready1 || !ready2) {
      publish(NAN,NAN,NAN,NAN,"SENSOR_ERROR",ready1,ready2,0,0);
      uint32_t t=millis(); while(millis()-t<500){server.handleClient();delay(1);} return;
    }
  }
  RMS s1,s2; bool ok1=true,ok2=true;
  uint32_t start=micros(), next=start; int overruns=0;
  for(int i=0;i<N;i++) {
    while((int32_t)(micros()-next)<0) yield();
    int16_t a[3],b[3];
    ok1=readAccel(S1,a); ok2=readAccel(S2,b);
    if(!ok1 || !ok2) break;
    s1.add(a);s2.add(b); next+=INTERVAL_US;
    if((int32_t)(micros()-next)>0){++overruns;next=micros();}
    yield();
  }
  uint32_t elapsed=(micros()-start)/1000;
  if(!ok1 || !ok2){ready1=ok1;ready2=ok2;lastInit=millis();resetFilter();publish(NAN,NAN,NAN,NAN,"SENSOR_ERROR",ok1,ok2,elapsed,overruns);return;}
  float a=s1.value(),b=s2.value(),r=NAN,f=NAN; const char* status;
  if(s1.clipped || s2.clipped){resetFilter();status="CLIPPED";}
  else if(a<MIN_A1){resetFilter();status="NO_VIBRATION";}
  else {r=b/(a+0.000001f);ratios[pos]=r;pos=(pos+1)%5;if(count<5)++count;
    if(count<5)status="WARMING_UP";
    else {f=median5();status=f<R_LIMIT?"ABNORMAL":"NORMAL";}
  }
  publish(a,b,r,f,status,true,true,elapsed,overruns);
}
