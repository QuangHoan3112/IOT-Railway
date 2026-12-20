#pragma once
#include "sampling.h"
#include <string.h>

namespace rg {
constexpr char FeatureSchema[] = "rg-v3-256-1";
constexpr int Bins = Window / 2 + 1;
constexpr int FeatureCount = 23;
constexpr const char* FeatureNames[FeatureCount] = {
  "rms1","rms2","ratio","peak1","peak2","crest1","crest2",
  "dominant_hz_s1","dominant_hz_s2",
  "band1_s1","band1_s2","band1_ratio","band2_s1","band2_s2","band2_ratio",
  "band3_s1","band3_s2",
  "band1_frac_s1","band2_frac_s1","band3_frac_s1",
  "band1_frac_s2","band2_frac_s2","band3_frac_s2"
};
struct Features {
  float values[FeatureCount];
  float power[2][Bins];
  float fs = NAN;
  uint32_t seq = 0;
  uint64_t start_us = 0;
  uint8_t flags = 3;
  bool valid = false;
  const char* reason = "WARMING_UP";
};

// Incremental radix-2 FFT. A call handles at most 32 samples or butterflies.
// Caller owns a 512-sample ring and finishes processing within one 256-sample hop.
class FeatureProcessor {
  const Sample* ring = nullptr;
  unsigned start = 0, index = 0, axis = 0, width = 2, butterfly = 0;
  unsigned phase = 0;
  float mean[6], squares[2], peaks[2];
  float real[Window], imag[Window], hann[Window], cosine[Window/2], sine[Window/2];
  float windowEnergy = 0;
  const Sample& at(unsigned i) const { return ring[(start + i) % 512]; }
  static unsigned reverseBits(unsigned n) {
    unsigned r = 0;
    for (int i = 0; i < 8; ++i) { r = (r << 1) | (n & 1); n >>= 1; }
    return r;
  }
  void finish() {
    result.values[0] = sqrtf(squares[0] / Window);
    result.values[1] = sqrtf(squares[1] / Window);
    result.values[2] = result.values[0] > Eps ? result.values[1] / (result.values[0] + Eps) : 0;
    for (unsigned s = 0; s < 2; ++s) {
      result.values[3+s] = peaks[s];
      result.values[5+s] = result.values[s] > Eps ? peaks[s] / result.values[s] : 0;
      int dominant = 1;
      float energy[3] = {};
      for (int k = 1; k < Bins; ++k) {
        float hz = k * result.fs / Window;
        float p = result.power[s][k];
        if (p > result.power[s][dominant]) dominant = k;
        int band = hz >= 5 && hz < 20 ? 0 : hz >= 20 && hz < 45 ? 1 : hz >= 45 && hz <= 80 ? 2 : -1;
        if (band >= 0) energy[band] += p * result.fs / Window;
      }
      result.values[7+s] = dominant * result.fs / Window;
      result.values[9+s] = energy[0]; result.values[12+s] = energy[1]; result.values[15+s] = energy[2];
      float total=energy[0]+energy[1]+energy[2];
      unsigned base=17+s*3;
      result.values[base]=total>Eps?energy[0]/total:0;
      result.values[base+1]=total>Eps?energy[1]/total:0;
      result.values[base+2]=total>Eps?energy[2]/total:0;
    }
    result.values[11] = result.values[9] > Eps ? result.values[10] / result.values[9] : NAN;
    result.values[14] = result.values[12] > Eps ? result.values[13] / result.values[12] : NAN;
    result.valid = true;
      result.reason = "";
      phase = 0;
  }
public:
  Features result{};
  void init() {
    for (unsigned i = 0; i < Window; ++i) {
      hann[i] = 0.5f - 0.5f * cosf(6.28318530718f * i / (Window-1));
      windowEnergy += hann[i] * hann[i];
    }
    for (unsigned i = 0; i < Window/2; ++i) {
      cosine[i] = cosf(-6.28318530718f*i/Window);
      sine[i] = sinf(-6.28318530718f*i/Window);
    }
  }
  bool busy() const { return phase != 0; }
  void cancel() { phase = 0; }
  void begin(const Sample* samples, unsigned offset) {
    ring = samples; start = offset; index = axis = 0; phase = 1;
    result = Features();
    for (float& v : result.values) v = NAN;
    memset(mean, 0, sizeof(mean)); memset(squares, 0, sizeof(squares)); memset(peaks, 0, sizeof(peaks));
    result.seq = at(Window-1).seq; result.start_us = at(0).t_us;
    uint64_t span = at(Window-1).t_us - at(0).t_us;
    result.fs = span ? 1e6f*(Window-1)/span : NAN;
  }
  // Returns true exactly once when the output for the current window is ready.
  bool step() {
    if (!phase) return false;
    unsigned end = index + 32 < Window ? index + 32 : Window;
    if (phase == 1) {
      for (; index < end; ++index) {
        const Sample& s = at(index);
        result.flags &= s.flags | ~(S1Ok|S2Ok);
        result.flags |= s.flags & (Clipped|Timing);
        if (index && (s.seq != at(index-1).seq+1 || s.t_us-at(index-1).t_us < 4000 ||
                      s.t_us-at(index-1).t_us > 6000)) result.flags |= Timing;
        for (int a = 0; a < 6; ++a) mean[a] += s.raw[a]*Scale/Window;
      }
      if (index < Window) return false;
      if ((result.flags & 3) != 3) result.reason = "SENSOR_FAIL";
      else if (result.flags & Clipped) result.reason = "SATURATION";
      else if ((result.flags & Timing) || !isfinite(result.fs) || result.fs < 150 || result.fs > 250) result.reason = "SAMPLE_GAP";
      else { phase = 2; index = 0; return false; }
      phase = 0; return true;
    }
    if (phase == 2) {
      for (; index < end; ++index) {
        for (unsigned s = 0; s < 2; ++s) {
          float norm = 0;
          for (unsigned a = 0; a < 3; ++a) {
            float x = at(index).raw[s*3+a]*Scale - mean[s*3+a]; norm += x*x;
          }
          squares[s] += norm; peaks[s] = fmaxf(peaks[s], sqrtf(norm));
        }
      }
      if (index == Window) { phase = 3; index = 0; }
      return false;
    }
    if (phase == 3) {
      for (; index < end; ++index) {
        unsigned bit = reverseBits(index);
        real[bit] = (at(index).raw[axis]*Scale - mean[axis])*hann[index]; imag[bit] = 0;
      }
      if (index == Window) { phase = 4; butterfly = 0; width = 2; }
      return false;
    }
    if (phase == 4) {
      for (int n = 0; n < 32 && width <= Window; ++n) {
        unsigned half = width/2, j = butterfly % half, group = butterfly / half;
        unsigned a = group*width+j, b = a+half, tw = j*Window/width;
        float tr = real[b]*cosine[tw] - imag[b]*sine[tw];
        float ti = real[b]*sine[tw] + imag[b]*cosine[tw];
        real[b] = real[a]-tr; imag[b] = imag[a]-ti; real[a] += tr; imag[a] += ti;
        if (++butterfly == Window/2) { butterfly = 0; width *= 2; }
      }
      if (width > Window) { index = 1; phase = 5; }
      return false;
    }
    for (unsigned n = 0; n < 32 && index < Bins; ++n, ++index) {
      float p = (real[index]*real[index]+imag[index]*imag[index]) / (result.fs*windowEnergy);
      result.power[axis/3][index] += p*(index == Window/2 ? 1 : 2);
    }
    if (index < Bins) return false;
    if (++axis < 6) { phase = 3; index = 0; return false; }
    finish(); return true;
  }
};
}
