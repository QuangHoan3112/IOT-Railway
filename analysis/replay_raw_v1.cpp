// Replay genuine XYZ samples from capture_v1.py using the firmware detector.
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>
#include "../firmware/Railway_ESP8266/v1_algorithm.h"
using namespace railway;

int main(int argc, char** argv) {
  if (argc!=2) {std::cerr<<"Usage: replay_raw_v1 capture.csv > replay.csv\n"; return 2;}
  std::ifstream input(argv[1]);
  if (!input) {std::cerr<<"Cannot open capture\n";return 2;}
  std::string line;
  std::getline(input,line);
  if (line.find("sample_sequence,time_us,flags,s1x") == std::string::npos) {
    std::cerr<<"Expected raw capture CSV\n";return 2;
  }
  Detector detector;
  uint32_t previous=0, previousTime=0;
  bool hasPrevious=false;
  std::cout<<"sample_sequence,time_us,a1,a2,ratio,state,quality,alarm_active\n";
  while(std::getline(input,line)) {
    std::stringstream row(line);
    std::vector<std::string> columns;
    std::string cell;
    while(std::getline(row,cell,',')) columns.push_back(cell);
    if(columns.size()!=10) {std::cerr<<"Malformed row\n";return 2;}
    const uint32_t seq=std::stoul(columns[1]);
    Pair p{};
    p.timeUs=std::stoul(columns[2]);
    const unsigned flags=std::stoul(columns[3]);
    for(unsigned i=0;i<6;++i) {
      long value=std::stol(columns[i+4]);
      if(value<-32768||value>32767) return 2;
      p.raw[i]=int16_t(value);
    }
    const bool gap=hasPrevious && (uint32_t(seq-previous)!=1 || uint32_t(p.timeUs-previousTime)>8000);
    hasPrevious=true; previous=seq; previousTime=p.timeUs;
    bool changed;
    if((flags&3)!=3) changed=detector.invalidate(State::SensorError,Quality::SensorError);
    else if(flags&4) changed=detector.invalidate(State::Clipped,Quality::Clipped);
    else if(gap || (flags&8)) changed=detector.invalidate(State::Uncertain,Quality::TimingGap);
    else changed=detector.add(p);
    if(changed) {
      const Reading& r=detector.reading();
      std::cout<<seq<<','<<p.timeUs<<','<<r.a1<<','<<r.a2<<','<<r.ratio<<','
               <<name(r.state)<<','<<name(r.quality)<<','<<r.alarm<<'\n';
    }
  }
}
