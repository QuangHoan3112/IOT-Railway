#pragma once
#include "condition.h"
#include "model.h"
namespace rg {
struct Decision {
  const char* state = "UNKNOWN";
  const char* primary = "BASELINE_MISSING";
  const char* prediction = "UNAVAILABLE";
  const char* reasons[6] = {};
  unsigned reasonCount = 0, severe = 0, loose = 0, stable = 0;
  unsigned latch = 0;
  void add(const char* reason) {
    if (!reason || !*reason || reasonCount >= 6) return;
    for (unsigned i=0;i<reasonCount;++i) if(!strcmp(reasons[i],reason)) return;
    reasons[reasonCount++] = reason;
  }
  void update(const Features& f, const Baseline& b, const Condition& c, const Legacy& v1, bool calibrating,
              bool modelReady, const char* inferred) {
    reasonCount=0; prediction="UNAVAILABLE";
    if (!f.valid || !b.valid() || calibrating || !strcmp(c.state,"SENSOR_ERROR") ||
        !strcmp(c.reason,"CONTEXT_MISMATCH") || !strcmp(c.reason,"WARMING_UP")) {
      severe=loose=stable=0; state=c.state; primary=c.reason; add(primary);
      if (!modelReady) add("MODEL_UNAVAILABLE");
      return;
    }
    if (modelReady) prediction=inferred;
    else add("MODEL_UNAVAILABLE");
    bool mlSevere=!strcmp(prediction,"DISCONNECTED") || !strcmp(prediction,"SEVERELY_LOOSE");
    bool mlLoose=!strcmp(prediction,"LOOSE");
    bool ood=modelReady && !strcmp(prediction,"UNKNOWN");
    severe=mlSevere?severe+1:0; loose=mlLoose?loose+1:0;
    bool v1Alert=!strcmp(v1.status,"ABNORMAL");
    bool drift=!strcmp(c.state,"WARNING");
    unsigned requested=severe>=2 ? 2 : (loose>=3 || v1Alert || drift ? 1 : 0);
    if (requested) { if(requested>latch) latch=requested; stable=0; }
    else if (!mlSevere && !mlLoose && !ood && !strcmp(c.state,"NORMAL")) {
      if (++stable>=4) latch=0;
    } else stable=0;
    if (v1Alert) add("RATIO_ALERT"); // provisional legacy threshold, warning only
    if (drift) add("EWMA_DRIFT");
    if (mlSevere) add("ML_SEVERE");
    if (mlLoose) add("ML_LOOSE");
    if (ood) add("MODEL_OUT_OF_DISTRIBUTION");
    if (latch==2) { state="CRITICAL"; primary=mlSevere?"ML_SEVERE":"RECOVERY_PENDING"; }
    else if (latch==1) { state="WARNING"; primary=drift?"EWMA_DRIFT":v1Alert?"RATIO_ALERT":mlLoose?"ML_LOOSE":"RECOVERY_PENDING"; }
    else if (ood || mlSevere || mlLoose || strcmp(c.state,"NORMAL")) {
      state="UNKNOWN"; primary=ood?"MODEL_OUT_OF_DISTRIBUTION":mlSevere||mlLoose?"ML_PENDING":c.reason;
    } else { state="NORMAL"; primary=""; }
    add(primary);
  }
  void update(const Features& f, const Baseline& b, const Condition& c, const Legacy& v1, bool calibrating) {
    bool ready=modelAvailable();
    const char* inferred=ready && f.valid && b.valid() && !calibrating && strcmp(c.state,"UNKNOWN")?
      modelLabel(predictModel(f.values)) : "UNKNOWN";
    update(f,b,c,v1,calibrating,ready,inferred);
  }
};
}
