#pragma once
#include "features.h"
namespace rg {
// Replaced only by a successfully evaluated training export.
inline bool modelAvailable() { return false; }
inline const char* modelId() { return "UNAVAILABLE"; }
inline int predictModel(const float*) { return -1; }
inline const char* modelLabel(int) { return "UNAVAILABLE"; }
}
