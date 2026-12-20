#pragma once
#include <stdint.h>
#include <stddef.h>
#include <math.h>

namespace rg {
constexpr uint16_t Window = 256;
constexpr uint32_t PeriodUs = 5000;
constexpr float Scale = 9.80665f / 4096.0f;
constexpr float MinExcitation = 0.10f;
constexpr float Eps = 1e-6f;
constexpr unsigned FilterWindows = 3;
enum Flag : uint8_t { S1Ok = 1, S2Ok = 2, Clipped = 4, Timing = 8 };

struct Sample {
  uint64_t t_us;
  uint32_t seq;
  int16_t raw[6];
  uint8_t flags;
};

inline bool valid(const Sample& s) {
  return s.flags == (S1Ok | S2Ok);
}

inline uint16_t crc16(const uint8_t* bytes, size_t size) {
  uint16_t crc = 0xffff;
  while (size--) {
    crc ^= uint16_t(*bytes++) << 8;
    for (int i = 0; i < 8; ++i)
      crc = crc & 0x8000 ? (crc << 1) ^ 0x1021 : crc << 1;
  }
  return crc;
}

// Wire format is little endian, independent of Sample's native alignment.
struct __attribute__((packed)) RawFrame {
  uint16_t magic;
  uint32_t boot;
  uint32_t sequence;
  uint64_t t_us;
  int16_t raw[6];
  uint8_t flags;
  uint16_t crc;
};
static_assert(sizeof(RawFrame) == 33, "RawFrame protocol");

struct Rms {
  unsigned n = 0;
  float mean[3] = {}, m2[3] = {};
  void add(const int16_t* raw) {
    ++n;
    for (int i = 0; i < 3; ++i) {
      float x = raw[i] * Scale;
      float d = x - mean[i];
      mean[i] += d / n;
      m2[i] += d * (x - mean[i]);
    }
  }
  float value() const {
    return n ? sqrtf(fmaxf(0, (m2[0] + m2[1] + m2[2]) / n)) : NAN;
  }
};

struct Legacy {
  Rms s1, s2;
  unsigned count = 0, filterCount = 0, pos = 0;
  float ratios[FilterWindows] = {}, a1 = NAN, a2 = NAN, ratio = NAN, filtered = NAN;
  float threshold = 0.45f;
  uint8_t flags = S1Ok | S2Ok;
  const char* status = "WARMING_UP";
  bool add(const Sample& sample) {
    flags &= sample.flags | ~(S1Ok | S2Ok);
    flags |= sample.flags & (Clipped | Timing);
    if (valid(sample)) {
      s1.add(sample.raw);
      s2.add(sample.raw + 3);
    }
    if (++count < 100) return false;
    a1 = s1.value(); a2 = s2.value(); ratio = filtered = NAN;
    if ((flags & 3) != 3) status = "SENSOR_ERROR";
    else if (flags & Clipped) status = "CLIPPED";
    else if (flags & Timing) status = "WARMING_UP";
    else if (a1 < MinExcitation) status = "NO_VIBRATION";
    else {
      ratio = a2 / (a1 + Eps);
      ratios[pos] = ratio;
      pos = (pos + 1) % FilterWindows;

      if (filterCount < FilterWindows) ++filterCount;

      if (filterCount == FilterWindows) {
          float sorted[FilterWindows];

          for (unsigned i = 0; i < FilterWindows; ++i)
              sorted[i] = ratios[i];

          for (unsigned i = 1; i < FilterWindows; ++i)
              for (unsigned j = i; j > 0 && sorted[j] < sorted[j - 1]; --j) {
                  float t = sorted[j];
                  sorted[j] = sorted[j - 1];
                  sorted[j - 1] = t;
              }

          filtered = sorted[1];
          status = filtered < threshold ? "ABNORMAL" : "NORMAL";
      } else {
          status = "WARMING_UP";
      }
    }
    if (!isfinite(ratio)) filterCount = pos = 0;
    s1 = Rms(); s2 = Rms(); count = 0; flags = S1Ok | S2Ok;
    return true;
  }
};
} // namespace rg
