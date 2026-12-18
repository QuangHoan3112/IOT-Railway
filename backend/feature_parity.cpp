#include "../firmware/RailGuard_V2/features.h"
#include <cstdio>
int main() {
  rg::Sample ring[512]{};
  rg::FeatureProcessor dsp;
  dsp.init();
  for (int j = 0; j < 10; ++j) {
    for (int i = 0; i < 256; ++i) {
      auto& s = ring[i]; s.t_us = i*5000; s.seq = i+1; s.flags = 3;
      for (int k = 0; k < 6; ++k) {
        double hz = 8 + j*2.5 + k*.3;
        s.raw[k] = int16_t((2000+k*100)*sin(6.28318530718*hz*i/200.0) + 1000*k);
        printf("%d ", s.raw[k]);
      }
      printf("\n");
    }
    dsp.begin(ring,0);
    while (!dsp.step()) {}
    for (float v : dsp.result.values) printf("%.9g ",v);
    printf("\n");
    for (int s = 0; s < 2; ++s) {
      for (float v : dsp.result.power[s]) printf("%.9g ", v);
      printf("\n");
    }
  }
}
