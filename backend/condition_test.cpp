#include "../firmware/RailGuard_V2/condition.h"
#include <cassert>
#include <cstring>
int main() {
  rg::Features f{};
  f.valid=true; f.values[0]=1.5; f.values[2]=.9; f.fs=200; f.reason="";
  rg::Calibration calibration; rg::Baseline b; rg::Condition c;
  c.update(f,b,false); assert(!strcmp(c.state,"UNKNOWN"));
  calibration.start("motor-1");
  for(unsigned i=0;i<59;++i) assert(!calibration.add(f,b,1));
  assert(calibration.add(f,b,1)); assert(b.valid());
  for(int i=0;i<3;++i)c.update(f,b,false);
  assert(!strcmp(c.state,"NORMAL"));
  f.values[2]=.5;
  for(int i=0;i<10;++i)c.update(f,b,false);
  assert(!strcmp(c.state,"WARNING")); assert(c.health<50);
  f.valid=false; f.reason="SENSOR_FAIL"; c.update(f,b,false);
  assert(!strcmp(c.state,"SENSOR_ERROR")); assert(isnan(c.health));
  f.valid=true; f.reason=""; f.values[2]=.9;
  for(int i=0;i<7;++i)c.update(f,b,false);
  assert(!strcmp(c.state,"NORMAL"));
  f.values[0]=3.5; c.update(f,b,false); assert(!strcmp(c.reason,"CONTEXT_MISMATCH"));
}
