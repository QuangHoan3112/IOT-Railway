#include "../firmware/RailGuard_V2/decision.h"
#include <cassert>
int main() {
  rg::Features f{}; f.valid=true; f.reason=""; f.values[0]=1.5; f.values[2]=.9; f.fs=200;
  rg::Baseline b; b.generation=1;b.rms=1.5;b.center=.9;b.mad=.01;b.rmsMad=.01;b.fs=200;
  rg::Condition c; rg::Legacy v; rg::Decision d;
  for(int i=0;i<4;++i) {c.update(f,b,false);d.update(f,b,c,v,false);}
  assert(!strcmp(d.state,"NORMAL"));assert(!strcmp(d.prediction,"UNAVAILABLE"));
  v.status="ABNORMAL"; d.update(f,b,c,v,false);assert(!strcmp(d.state,"WARNING"));
  f.valid=false;f.reason="SENSOR_FAIL";c.update(f,b,false);d.update(f,b,c,v,false);assert(!strcmp(d.state,"SENSOR_ERROR"));
  f.valid=true;f.reason="";v.status="NORMAL";
  for(int i=0;i<9;++i){c.update(f,b,false);d.update(f,b,c,v,false);}
  assert(!strcmp(d.state,"NORMAL"));
  d.update(f,b,c,v,false,true,"DISCONNECTED");assert(!strcmp(d.state,"UNKNOWN"));
  d.update(f,b,c,v,false,true,"DISCONNECTED");assert(!strcmp(d.state,"CRITICAL"));
  for(int i=0;i<4;++i)d.update(f,b,c,v,false,true,"NORMAL");
  assert(!strcmp(d.state,"NORMAL"));
  d.update(f,b,c,v,false,true,"UNKNOWN");assert(!strcmp(d.state,"UNKNOWN"));
}
