
#pragma once
#include "features.h"
#include <string.h>

namespace rg {
constexpr unsigned CalibrationWindows = 10;
constexpr unsigned MaxCalibrationAttempts = 30;
constexpr float Alpha = .2f;
constexpr unsigned MonitoredFeatures[] = {0,1,2,5,6,7,8,17,18,19,20,21,22};
constexpr float FeatureWeights[] = {.08f,.08f,.14f,.08f,.08f,.05f,.05f,.07f,.07f,.07f,.07f,.07f,.07f};
constexpr unsigned MonitoredCount = sizeof(MonitoredFeatures)/sizeof(MonitoredFeatures[0]);

struct Baseline {
  uint32_t magic = 0x52474233;
  uint32_t generation = 0;
  float center = NAN, mad = NAN, rms = NAN, rmsMad = NAN, fs = NAN;
  float featureCenter[FeatureCount] = {};
  float featureMad[FeatureCount] = {};
  char context[64] = {};
  uint16_t crc = 0;

  bool valid() const {
    if (magic != 0x52474233 || !generation || !isfinite(center) || center < 0 ||
        !isfinite(mad) || mad < 0 || !isfinite(rms) || rms < MinExcitation ||
        !isfinite(rmsMad) || rmsMad < 0 || !isfinite(fs) || fs < 180 || fs > 220) return false;

    for (unsigned i=0;i<MonitoredCount;++i) {
      unsigned k=MonitoredFeatures[i];
      if (!isfinite(featureCenter[k]) || !isfinite(featureMad[k]) || featureMad[k]<0) return false;
    }
    return true;
  }
};

struct Calibration {
  float ratios[CalibrationWindows] = {};
  float excitation[CalibrationWindows] = {};
  float featureSamples[MonitoredCount][CalibrationWindows] = {};
  float meanFs = 0;
  unsigned count = 0;
  unsigned attempts = 0;
  uint32_t job = 0;
  const char* state = "IDLE";
  const char* reason = "";
  char context[64] = {};

  bool running() const {
    return strcmp(state,"RUNNING") == 0;
  }

  void start(const char* motor) {
    strncpy(context,motor,sizeof(context)-1);
    context[sizeof(context)-1] = 0;
    ++job;
    count = 0;
    attempts = 0;
    meanFs = 0;
    state = "RUNNING";
    reason = "";
  }

  void fail(const char* code) {
    state = "FAILED";
    reason = code;
  }

  bool add(const Features& f, Baseline& candidate, uint32_t generation) {
    if (!running()) return false;

    ++attempts;

    if (!f.valid) {
      if (attempts >= MaxCalibrationAttempts)
        fail(f.reason[0] ? f.reason : "SAMPLE_GAP");
      return false;
    }

    for (unsigned i=0;i<MonitoredCount;++i) {
      float v=f.values[MonitoredFeatures[i]];
      if (!isfinite(v)) {
        if (attempts >= MaxCalibrationAttempts)
          fail("INVALID_FEATURE");
        return false;
      }
      featureSamples[i][count]=v;
    }

    ratios[count]=f.values[2];
    excitation[count]=f.values[0];
    meanFs += f.fs / CalibrationWindows;
    ++count;

    if (count < CalibrationWindows) {
      if (attempts >= MaxCalibrationAttempts)
        fail("NOT_ENOUGH_VALID_WINDOWS");
      return false;
    }

    candidate = Baseline();
    candidate.generation = generation;
    candidate.center = 0;
    candidate.rms = 0;
    candidate.fs = meanFs;

    for (unsigned i=0;i<CalibrationWindows;++i) {
      candidate.center += ratios[i] / CalibrationWindows;
      candidate.rms += excitation[i] / CalibrationWindows;
    }

    candidate.mad = 0;
    candidate.rmsMad = 0;

    for (unsigned i=0;i<CalibrationWindows;++i) {
      candidate.mad += fabsf(ratios[i]-candidate.center) / CalibrationWindows;
      candidate.rmsMad += fabsf(excitation[i]-candidate.rms) / CalibrationWindows;
    }

    for (unsigned j=0;j<MonitoredCount;++j) {
      unsigned k=MonitoredFeatures[j];
      candidate.featureCenter[k]=0;

      for (unsigned i=0;i<CalibrationWindows;++i)
        candidate.featureCenter[k] += featureSamples[j][i] / CalibrationWindows;

      candidate.featureMad[k]=0;

      for (unsigned i=0;i<CalibrationWindows;++i)
        candidate.featureMad[k] += fabsf(featureSamples[j][i]-candidate.featureCenter[k]) / CalibrationWindows;
    }

    strncpy(candidate.context,context,sizeof(candidate.context)-1);

    if (!candidate.valid()) {
      fail("INVALID_BASELINE");
      return false;
    }

    state = "SAVING";
    return true;
  }
};

struct Condition {
  float ewma = NAN, deviation = NAN, health = NAN;
  unsigned warm = 0, abnormal = 0, stable = 0;
  bool warning = false;
  const char* state = "UNKNOWN";
  const char* reason = "BASELINE_MISSING";

  void reset() {
    ewma = deviation = health = NAN;
    warm = abnormal = stable = 0;
    warning = false;
  }

  float score(const Features& f, const Baseline& b) const {
    float total=0;

    for (unsigned i=0;i<MonitoredCount;++i) {
      unsigned k=MonitoredFeatures[i];
      float value=f.values[k], center=b.featureCenter[k];
      float floorValue = (k==7 || k==8) ? 1.0f : (k==0 || k==1 || k>=17) ? .01f : .05f;
      float scale=fmaxf(1.4826f*b.featureMad[k],fmaxf(.05f*fabsf(center),floorValue));
      float z=fminf(6.0f,fabsf(value-center)/scale);
      total += FeatureWeights[i]*z;
    }

    return total;
  }

  void update(const Features& f, const Baseline& b, bool calibrating) {
    if (!f.valid || !b.valid() || calibrating) {
      reset();
      state = strcmp(f.reason,"SENSOR_FAIL") == 0 ? "SENSOR_ERROR" : "UNKNOWN";
      reason = !f.valid ? f.reason : calibrating ? "CALIBRATING" : "BASELINE_MISSING";
      return;
    }

    float tolerance = fmaxf(3*1.4826f*b.rmsMad,.25f*b.rms);

    if (fabsf(f.values[0]-b.rms) > tolerance || fabsf(f.fs-b.fs) > 5) {
      reset();
      state = "UNKNOWN";
      reason = "CONTEXT_MISMATCH";
      return;
    }

    float current=score(f,b);
    ewma = isfinite(ewma) ? Alpha*current+(1-Alpha)*ewma : current;
    deviation=ewma;
    health=100*fmaxf(0,1-fminf(1,deviation/6));

    if (++warm < 1) {
      state="UNKNOWN";
      reason="WARMING_UP";
      return;
    }

    if (deviation >= 2.5f) {
      ++abnormal;
      stable=0;
      if (abnormal>=3) warning=true;
    }
    else if (deviation < 1.5f) {
      abnormal=0;
      if (++stable>=4) warning=false;
    }
    else {
      abnormal=stable=0;
    }

    if (warning) {
      state="WARNING";
      reason="MULTI_FEATURE_ANOMALY";
    }
    else if (deviation>=2.5f) {
      state="UNKNOWN";
      reason="ANOMALY_PENDING";
    }
    else {
      state="NORMAL";
      reason="";
    }
  }
};
}
