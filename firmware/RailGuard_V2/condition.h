#pragma once
#include "features.h"

namespace rg {
constexpr unsigned CalibrationWindows = 60;
constexpr float Alpha = .2f;
struct Baseline {
  uint32_t magic = 0x52474232;
  uint32_t generation = 0;
  float center = NAN, mad = NAN, rms = NAN, rmsMad = NAN, fs = NAN;
  char context[64] = {};
  uint16_t crc = 0;
  bool valid() const {
    return magic == 0x52474232 && generation && isfinite(center) && center >= 0 &&
           isfinite(mad) && mad >= 0 && isfinite(rms) && rms >= MinExcitation &&
           isfinite(rmsMad) && rmsMad >= 0 && isfinite(fs) && fs >= 180 && fs <= 220;
  }
};

inline float median(float* x, unsigned n) {
  for (unsigned i = 1; i < n; ++i)
    for (unsigned j = i; j > 0 && x[j] < x[j-1]; --j) {
      float t = x[j]; x[j] = x[j-1]; x[j-1] = t;
    }
  return (x[(n-1)/2] + x[n/2]) * .5f;
}

struct Calibration {
  float ratios[CalibrationWindows], excitation[CalibrationWindows];
  float meanFs = 0;
  unsigned count = 0;
  uint32_t job = 0;
  const char* state = "IDLE";
  const char* reason = "";
  char context[64] = {};
  bool running() const { return strcmp(state,"RUNNING") == 0; }
  void start(const char* motor) {
    strncpy(context,motor,sizeof(context)-1); context[sizeof(context)-1] = 0;
    ++job; count = 0; meanFs = 0; state = "RUNNING"; reason = "";
  }
  void fail(const char* code) { state = "FAILED"; reason = code; }
  bool add(const Features& f, Baseline& candidate, uint32_t generation) {
    if (!running()) return false;
    if (!f.valid) { fail(f.reason); return false; }
    ratios[count] = f.values[2]; excitation[count] = f.values[0]; meanFs += f.fs / CalibrationWindows;
    if (++count < CalibrationWindows) return false;
    candidate = Baseline(); candidate.generation = generation;
    candidate.center = median(ratios,count); candidate.rms = median(excitation,count); candidate.fs = meanFs;
    for (unsigned i = 0; i < count; ++i) {
      ratios[i] = fabsf(ratios[i]-candidate.center);
      excitation[i] = fabsf(excitation[i]-candidate.rms);
    }
    candidate.mad = median(ratios,count); candidate.rmsMad = median(excitation,count);
    strncpy(candidate.context,context,sizeof(candidate.context)-1);
    // Exploratory stability constraints, recorded in the manifest.
    if (!candidate.valid() || candidate.mad > fmaxf(.02f,.10f*candidate.center) ||
        candidate.rmsMad > .15f*candidate.rms) {
      fail("UNSTABLE_BASELINE"); return false;
    }
    state = "SAVING"; return true;
  }
};

struct Condition {
  float ewma = NAN, deviation = NAN, health = NAN;
  unsigned warm = 0, abnormal = 0, stable = 0;
  bool warning = false;
  const char* state = "UNKNOWN";
  const char* reason = "BASELINE_MISSING";
  void reset() {
    ewma = deviation = health = NAN; warm = abnormal = stable = 0;
  }
  void update(const Features& f, const Baseline& b, bool calibrating) {
    if (!f.valid || !b.valid() || calibrating) {
      reset(); state = strcmp(f.reason,"SENSOR_FAIL") == 0 ? "SENSOR_ERROR" : "UNKNOWN";
      reason = !f.valid ? f.reason : calibrating ? "CALIBRATING" : "BASELINE_MISSING"; return;
    }
    float tolerance = fmaxf(3*1.4826f*b.rmsMad,.25f*b.rms);
    if (fabsf(f.values[0]-b.rms) > tolerance || fabsf(f.fs-b.fs) > 5) {
      reset(); state = "UNKNOWN"; reason = "CONTEXT_MISMATCH"; return;
    }
    ewma = isfinite(ewma) ? Alpha*f.values[2]+(1-Alpha)*ewma : f.values[2];
    deviation = fabsf(ewma-b.center)/fmaxf(.02f,1.4826f*b.mad);
    health = 100*fmaxf(0,1-fminf(1,deviation/6));
    if (++warm < 3) { state = "UNKNOWN"; reason = "WARMING_UP"; return; }
    if (deviation >= 3) { ++abnormal; stable=0; if (abnormal >= 3) warning=true; }
    else if (deviation < 2) { abnormal=0; if (++stable >= 4) warning=false; }
    else { abnormal=stable=0; }
    if (warning) { state = "WARNING"; reason = "EWMA_DRIFT"; }
    else if (deviation >= 3) { state = "UNKNOWN"; reason = "EWMA_PENDING"; }
    else { state = "NORMAL"; reason = ""; }
  }
};
}
