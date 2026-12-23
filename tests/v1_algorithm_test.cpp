#include <cassert>
#include <cstdio>
#include <cmath>
#include <vector>
#include <algorithm>
#include <chrono>
#include "../firmware/Railway_ESP8266/v1_algorithm.h"
using namespace railway;

Pair wave(uint32_t tick, float a1, float a2, float frequency = 30) {
  Pair p{};
  p.timeUs = tick * PeriodUs;
  const float s = sqrtf(2.f) * sinf(2.f * 3.14159265359f * frequency * tick / 200.f);
  p.raw[0] = int16_t(lroundf(a1 * s / Scale));
  p.raw[3] = int16_t(lroundf(a2 * s / Scale));
  p.raw[2] = p.raw[5] = 8192; // DC gravity must be removed.
  return p;
}
void feed(Detector& d, uint32_t& tick, unsigned count, float a1, float a2, float f=30) {
  while (count--) d.add(wave(tick++,a1,a2,f));
}

class Legacy {
  RollingRms rms;
  std::vector<float> ratios;
public:
  bool alarm=false;
  void add(Pair p) {
    rms.add(p);
    if(rms.size()!=Window) return;
    float a=rms.rms(0), b=rms.rms(1);
    rms.clear();
    if(a<.3f) { ratios.clear();alarm=false;return; }
    ratios.push_back(b/(a+1e-6f));
    if(ratios.size()>5) ratios.erase(ratios.begin());
    if(ratios.size()==5) {
      auto copy=ratios;
      std::sort(copy.begin(),copy.end());
      alarm=copy[2]<.45f;
    }
  }
};

int main() {
  uint32_t next=5000;
  assert(!takeDeadline(4999,next).due);
  auto onTime=takeDeadline(5000,next);
  assert(onTime.due && !onTime.late && next==10000);
  auto jitter=takeDeadline(11501,next);
  assert(jitter.due && jitter.late && jitter.skipped==0 && next==15000);
  auto stalled=takeDeadline(31200,next);
  assert(stalled.due && stalled.late && stalled.skipped==3 && next==35000);
  assert(!takeDeadline(31201,next).due); // never catch up with fake samples
  next=0xffffff00u;
  assert(takeDeadline(0xffffff00u,next).due);
  assert(!takeDeadline(0,next).due);
  assert(takeDeadline(next,next).due);
  printf("Fixed schedule: bounded jitter, skipped ticks, no catch-up, wrap PASS\n");
  RollingRms rolling;
  Pair p{};
  for (unsigned i=0;i<500;++i) {
    // Extreme ADC values exercise exact integer accumulation without overflow.
    for (unsigned k=0;k<6;++k) p.raw[k]=(i%2)?32767:-32768;
    p.timeUs=i*PeriodUs;
    rolling.add(p);
    if (i>=99) {
      const double expected=32767.5*double(Scale)*sqrt(3.);
      assert(fabs(rolling.rms(0)-expected)<.001);
    }
  }
  rolling.clear();
  for(unsigned i=0;i<100;++i) rolling.add(wave(i,1.2f,.9f));
  assert(fabs(rolling.rms(0)-1.2)<.002 && fabs(rolling.rms(1)-.9)<.002);
  assert(rolling.spanUs()==495000);

  for (Mode mode : {Mode::Consecutive,Mode::Hysteresis,Mode::Sliding}) {
    Config c; c.mode=mode;
    Detector d(c);
    uint32_t tick=0;
    assert(d.reading().state==State::WarmingUp);
    feed(d,tick,100,0,0);
    assert(d.reading().state==State::NoVibration);
    feed(d,tick,200,1,.8);
    assert(d.reading().state==State::Normal);
    feed(d,tick,100,.05,1);
    assert(d.reading().state==(mode==Mode::Consecutive?State::NoVibration:State::Uncertain));
    assert(!isfinite(d.reading().ratio));
    feed(d,tick,25,1,.1);
    assert(!d.reading().alarm); // insufficient time for confirmation
    feed(d,tick,250,1,.8);
    assert(!d.reading().alarm);
    feed(d,tick,300,1,.2);
    assert(d.reading().alarm && d.reading().state==State::Abnormal);
    if(mode!=Mode::Consecutive) {
      feed(d,tick,300,1,.50);
      assert(d.reading().alarm); // deadband
    }
    d.invalidate(State::SensorError,Quality::SensorError);
    assert(d.reading().alarm && d.reading().state==State::SensorError);
    feed(d,tick,99,1,.9);
    assert(d.reading().alarm);
    p=wave(tick++,1,.9); p.raw[3]=32767;
    d.add(p);
    assert(d.reading().alarm && d.reading().state==State::Clipped);
    d.invalidate(State::Uncertain,Quality::TimingGap);
    assert(d.reading().alarm && d.reading().state==State::Uncertain);
    feed(d,tick,300,1,.9);
    assert(!d.reading().alarm && d.reading().state==State::Normal);
    printf("%s: all states, clipping, gap, alarm latch, recovery PASS\n", name(mode));
  }

  std::vector<double> latencies, coldLatencies;
  unsigned shortAlarms=0, oneSecondAlarms=0, oldOneSecondAlarms=0, noisyFalseAlarms=0, sustainedDetected=0;
  std::vector<double> legacyLatencies;
  for (float frequency : {5.f,10.f,20.f,30.f,40.f}) {
    for (unsigned offset=0;offset<100;++offset) {
      Detector d;
      uint32_t tick=0;
      feed(d,tick,400+offset,1,.8,frequency);
      uint32_t onset=tick;
      while(tick<onset+400 && !d.reading().alarm)
        d.add(wave(tick++,1,.2,frequency));
      if (d.reading().alarm) {
        ++sustainedDetected;
        latencies.push_back((tick-onset)*5.);
      }
      Detector cold;
      tick=0;
      while(tick<400 && !cold.reading().alarm) cold.add(wave(tick++,1,.2,frequency));
      assert(cold.reading().alarm);
      coldLatencies.push_back(tick*5.);
      Detector pulse;
      tick=0;
      feed(pulse,tick,400+offset,1,.8,frequency);
      bool pulseAlarm=false;
      for(unsigned i=0;i<420;++i) {
        pulse.add(wave(tick++,1,i<20?.05f:.8f,frequency));
        pulseAlarm|=pulse.reading().alarm;
      }
      shortAlarms+=pulseAlarm;
      Detector shortEvent;
      tick=0;
      feed(shortEvent,tick,400+offset,1,.8,frequency);
      bool shortEventAlarm=false;
      for(unsigned i=0;i<600;++i) {
        shortEvent.add(wave(tick++,1,i<200?.2f:.8f,frequency));
        shortEventAlarm|=shortEvent.reading().alarm;
      }
      oneSecondAlarms+=shortEventAlarm;
      Legacy old;
      for(unsigned i=0;i<1200+offset;++i) old.add(wave(i,1,.8,frequency));
      bool oldShort=false;
      for(unsigned i=0;i<800;++i) {
        old.add(wave(1200+offset+i,1,i<200?.2f:.8f,frequency));
        oldShort|=old.alarm;
      }
      oldOneSecondAlarms+=oldShort;
      Legacy oldLong;
      for(unsigned i=0;i<1200+offset;++i) oldLong.add(wave(i,1,.8,frequency));
      for(unsigned i=0;i<800;++i) {
        oldLong.add(wave(1200+offset+i,1,.2,frequency));
        if(oldLong.alarm) {legacyLatencies.push_back((i+1)*5.);break;}
      }
      Detector noisy;
      tick=0;
      for (unsigned i=0;i<40;++i) {
        feed(noisy,tick,25,1,i%2?.48:.42,frequency);
        if(noisy.reading().alarm) {++noisyFalseAlarms;break;}
      }
    }
  }
  assert(sustainedDetected==500);
  std::sort(latencies.begin(),latencies.end());
  double p95=latencies[474];
  printf("Sliding synthetic sustained: 500/500, latency min/p95/max %.0f/%.0f/%.0f ms; cold max %.0f ms\n",
         latencies.front(),p95,latencies.back(),*std::max_element(coldLatencies.begin(),coldLatencies.end()));
  printf("100 ms pulse alarms: %u/500; 1 s fault alarms: %u/500; alternating near-threshold alarms: %u/500\n",shortAlarms,oneSecondAlarms,noisyFalseAlarms);
  assert(p95<=1500 && latencies.back()<=1500);
  assert(shortAlarms==0 && noisyFalseAlarms==0 && oneSecondAlarms==500);
  assert(legacyLatencies.size()==500);
  std::sort(legacyLatencies.begin(),legacyLatencies.end());
  printf("Original median5: 1 s fault alarms %u/500; sustained p95/max %.0f/%.0f ms\n",
    oldOneSecondAlarms,legacyLatencies[474],legacyLatencies.back());
  Detector wrapped;
  for(unsigned i=0;i<300;++i) {
    Pair x=wave(i,1,.2);
    x.timeUs=0xffff0000u + i*PeriodUs;
    wrapped.add(x);
  }
  assert(wrapped.reading().alarm);
  auto start=std::chrono::steady_clock::now();
  Detector perf;
  for(unsigned i=0;i<200000;++i) perf.add(wave(i,1,.8));
  auto elapsed=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
  printf("Host detector sizeof=%zu bytes; 200000 synthetic sample pairs %.1f ms (includes waveform generation)\n",sizeof(Detector),elapsed);
}
