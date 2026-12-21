#pragma once
#include <stdint.h>
#include <math.h>

namespace railway {
constexpr uint16_t Window = 100;
constexpr uint32_t PeriodUs = 5000;
constexpr float Scale = 9.80665f / 8192.0f;
enum class Mode { Consecutive, Hysteresis, Sliding };
enum class State { WarmingUp, NoVibration, Normal, Suspect, Abnormal, Uncertain, SensorError, Clipped };
enum class Quality { WarmingUp, Valid, LowExcitation, WeakReference, TimingGap, SensorError, Clipped };

inline const char* name(State s) {
  switch (s) {
    case State::WarmingUp: return "WARMING_UP";
    case State::NoVibration: return "NO_VIBRATION";
    case State::Normal: return "NORMAL";
    case State::Suspect: return "SUSPECT";
    case State::Abnormal: return "ABNORMAL";
    case State::Uncertain: return "UNCERTAIN";
    case State::SensorError: return "SENSOR_ERROR";
    case State::Clipped: return "CLIPPED";
  }
  return "UNCERTAIN";
}
inline const char* name(Quality q) {
  switch (q) {
    case Quality::WarmingUp: return "WARMING_UP";
    case Quality::Valid: return "VALID";
    case Quality::LowExcitation: return "LOW_EXCITATION";
    case Quality::WeakReference: return "WEAK_REFERENCE";
    case Quality::TimingGap: return "TIMING_GAP";
    case Quality::SensorError: return "SENSOR_ERROR";
    case Quality::Clipped: return "CLIPPED";
  }
  return "TIMING_GAP";
}
inline const char* name(Mode m) {
  switch (m) {
    case Mode::Consecutive: return "consecutive";
    case Mode::Hysteresis: return "hysteresis";
    case Mode::Sliding: return "sliding";
  }
  return "sliding";
}

// Experimental parameters; calibrate on independently labelled measurements.
struct Config {
  Mode mode = Mode::Sliding;
  float minA1 = 0.30f;
  float minA2 = 0.30f;
  float enter = 0.45f;
  float exit = 0.55f;
  uint32_t confirmMs = 500;
  uint32_t recoverMs = 500;
  uint16_t hop() const { return mode == Mode::Sliding ? 25 : Window; }
};

struct Deadline {
  bool due;
  uint32_t skipped;
  bool late;
};

inline Deadline takeDeadline(uint32_t now, uint32_t& next) {
  if (int32_t(now - next) < 0) return {false, 0, false};
  const uint32_t lateness = now - next;
  const uint32_t skipped = lateness / PeriodUs;
  next += (skipped + 1) * PeriodUs;
  return {true, skipped, lateness > 1500};
}

struct Pair {
  int16_t raw[6];
  uint32_t timeUs;
};

class RollingRms {
  Pair ring[Window]{};
  int64_t sum[6]{}, squares[6]{};
  uint16_t head = 0, count = 0;
  void accumulate(const Pair& pair, int direction) {
    for (unsigned axis = 0; axis < 6; ++axis) {
      // Squaring any signed 16-bit sample fits in signed 32 bits.
      int32_t x = pair.raw[axis];
      sum[axis] += direction * x;
      squares[axis] += direction * x * x;
    }
  }
public:
  void clear() {
    head = count = 0;
    for (unsigned i = 0; i < 6; ++i) sum[i] = squares[i] = 0;
  }
  void add(const Pair& pair) {
    if (count == Window) accumulate(ring[head], -1);
    else ++count;
    ring[head] = pair;
    accumulate(pair, 1);
    head = (head + 1) % Window;
  }
  uint16_t size() const { return count; }
  uint32_t spanUs() const {
    if (count < 2) return 0;
    return ring[(head + Window - 1) % Window].timeUs -
           ring[(head + Window - count) % Window].timeUs;
  }
  float rms(unsigned sensor) const {
    if (!count) return NAN;
    int64_t energy = 0;
    for (unsigned axis = sensor * 3; axis < sensor * 3 + 3; ++axis)
      energy += int64_t(count) * squares[axis] - sum[axis] * sum[axis];
    return sqrtf(float(energy)) * Scale / count;
  }
};

struct Reading {
  State state = State::WarmingUp;
  Quality quality = Quality::WarmingUp;
  float a1 = NAN, a2 = NAN, ratio = NAN, fs = NAN;
  uint32_t windowMs = 0, abnormalMs = 0, recoveryMs = 0;
  uint16_t count = 0, evidence = 0;
  bool alarm = false;
};

class Detector {
  Config config;
  RollingRms rms;
  Reading result;
  uint16_t pending = 0, invalidTicks = 0, lowCount = 0, highCount = 0;
  uint32_t lowSince = 0, highSince = 0;

  void resetEvidence() {
    lowCount = highCount = 0;
    result.abnormalMs = result.recoveryMs = 0;
    result.evidence = 0;
  }
  void classify(uint32_t now) {
    result.a1 = rms.rms(0);
    result.a2 = rms.rms(1);
    result.ratio = NAN;
    if (result.a1 < config.minA1) {
      resetEvidence();
      const bool weakReference = config.mode != Mode::Consecutive && result.a2 >= config.minA2;
      result.state = weakReference ? State::Uncertain : State::NoVibration;
      result.quality = weakReference ? Quality::WeakReference : Quality::LowExcitation;
      return;
    }
    result.quality = Quality::Valid;
    result.ratio = result.a2 / (result.a1 + 0.000001f);
    const float exitThreshold = config.mode == Mode::Consecutive ? config.enter : config.exit;
    const bool timed = config.mode == Mode::Sliding;

    if (result.ratio < config.enter) {
      highCount = 0;
      result.recoveryMs = 0;
      if (!lowCount) lowSince = now;
      if (lowCount < 65535) ++lowCount;
      result.abnormalMs = timed ? (now - lowSince) / 1000 : uint32_t(lowCount) * 500;
      result.evidence = lowCount;
      if (timed ? result.abnormalMs >= config.confirmMs : lowCount >= 2)
        result.alarm = true;
      result.state = result.alarm ? State::Abnormal : State::Suspect;
      return;
    }

    lowCount = 0;
    result.abnormalMs = 0;
    result.evidence = 0;
    if (result.alarm && result.ratio >= exitThreshold) {
      if (!highCount) highSince = now;
      if (highCount < 65535) ++highCount;
      result.recoveryMs = timed ? (now - highSince) / 1000 : uint32_t(highCount) * 500;
      if (timed ? result.recoveryMs >= config.recoverMs : highCount >= 2) {
        result.alarm = false;
        highCount = 0;
      }
    } else {
      highCount = 0;
      result.recoveryMs = 0;
    }
    result.state = result.alarm ? State::Abnormal : State::Normal;
  }

public:
  explicit Detector(Config settings = Config()) : config(settings) {}
  const Reading& reading() const { return result; }
  // Faults discard the interrupted window and pending evidence, but retain alarms.
  bool invalidate(State state, Quality quality) {
    const bool changed = result.state != state || result.quality != quality;
    rms.clear();
    pending = 0;
    resetEvidence();
    result.state = state;
    result.quality = quality;
    result.a1 = result.a2 = result.ratio = result.fs = NAN;
    result.count = 0;
    result.windowMs = 0;
    ++invalidTicks;
    if (changed || invalidTicks >= config.hop()) {
      invalidTicks = 0;
      return true;
    }
    return false;
  }

  bool add(const Pair& pair) {
    for (int16_t x : pair.raw)
      if (x >= 32700 || x <= -32700) return invalidate(State::Clipped, Quality::Clipped);
    invalidTicks = 0;
    rms.add(pair);
    ++pending;
    if (rms.size() < Window || pending < config.hop()) return false;
    pending = 0;
    const uint32_t span = rms.spanUs();
    if (!span) return invalidate(State::Uncertain, Quality::TimingGap);
    result.count = rms.size();
    result.windowMs = (span + PeriodUs + 500) / 1000;
    result.fs = float(Window - 1) * 1000000.0f / span;
    classify(pair.timeUs);
    return true;
  }
};
} // namespace railway
