"""Train and export RailGuard's Decision Tree using independently labelled raw sessions."""
import argparse
import csv
import hashlib
import json
import math
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import confusion_matrix, f1_score, accuracy_score, recall_score
from sklearn.model_selection import GroupShuffleSplit
from sklearn.tree import DecisionTreeClassifier

from railguard_features import NAMES, ML_TIME, ML_FFT, SCHEMA, windows, write_manifest

CLASSES = ["NORMAL", "LOOSE", "SEVERELY_LOOSE", "DISCONNECTED"]


def split_groups(y, groups):
    """Group by mounting/setup. All three partitions must contain every label."""
    classes = set(y)
    for train, rest in GroupShuffleSplit(n_splits=100, test_size=.4, random_state=42).split(y, y, groups):
        if set(y[train]) != classes or set(y[rest]) != classes or len(set(groups[rest])) < 2:
            continue
        for val, test in GroupShuffleSplit(n_splits=30, test_size=.5, random_state=73).split(rest, y[rest], groups[rest]):
            val, test = rest[val], rest[test]
            if set(y[val]) == classes and set(y[test]) == classes:
                return train, val, test
    raise ValueError("Insufficient independent setups per class for a 60/20/20 group split")


def metrics(y, prediction):
    y, prediction = np.asarray(y), np.asarray(prediction)
    normal = y == "NORMAL"
    disconnected = y == "DISCONNECTED"
    return {
        "n": len(y), "accuracy": float(accuracy_score(y,prediction)),
        "macro_f1": float(f1_score(y,prediction,average="macro",zero_division=0)),
        "recall_disconnected": float(np.mean(prediction[disconnected]=="DISCONNECTED")) if disconnected.any() else None,
        "false_alarm_normal": float(np.mean(~np.isin(prediction[normal],["NORMAL","UNKNOWN"]))) if normal.any() else None,
        "binary_f1": float(f1_score(y!="NORMAL",~np.isin(prediction,["NORMAL","UNKNOWN"]),average="macro",zero_division=0)),
        "unknown_rate":float(np.mean(prediction=="UNKNOWN")),
    }


def session_metrics(rows, indices, predictions):
    votes = {}
    for idx,prediction in zip(indices,predictions):
        row = rows[idx]
        votes.setdefault(row["session_id"], [row["label"], []])[1].append(prediction)
    y,t = [],[]
    for label,p in votes.values():
        y.append(label)
        t.append(max(sorted(set(p)), key=p.count))
    return metrics(y,t)


def cpp_header(tree, names, low, high, identity):
    import json as js
    t = tree.tree_
    def literal(value):
        return f"{float(value):.17e}f"
    lines = []
    def emit(node, depth):
        indent = "  "*depth
        if t.children_left[node] == t.children_right[node]:
            lines.append(f"{indent}return {int(np.argmax(t.value[node][0]))};")
            return
        index = NAMES.index(names[t.feature[node]])
        threshold=np.float32(t.threshold[node])
        if threshold>t.threshold[node]:
            threshold=np.nextafter(threshold,np.float32(-np.inf))
        lines.append(f"{indent}if (x[{index}] <= {literal(threshold)}) {{")
        emit(t.children_left[node],depth+1)
        lines.append(f"{indent}}} else {{")
        emit(t.children_right[node],depth+1)
        lines.append(f"{indent}}}")
    emit(0,1)
    checks = [f"  if (!isfinite(x[{NAMES.index(n)}]) || x[{NAMES.index(n)}] < {literal(l)} || x[{NAMES.index(n)}] > {literal(h)}) return -1;"
              for n,l,h in zip(names,low,high)]
    labels = ",".join(js.dumps(str(x)) for x in tree.classes_)
    return "\n".join(["#pragma once",'#include "features.h"',"namespace rg {",
                      "inline bool modelAvailable() { return true; }",
                      f'inline const char* modelId() {{ return "{identity}"; }}',
                      f"inline const char* modelLabel(int n) {{ static const char* labels[] = {{{labels}}}; return n<0 || n>={len(tree.classes_)} ? \"UNKNOWN\" : labels[n]; }}",
                      "inline int predictModel(const float* x) {",*checks,*lines,"}","}",""])


def ood_predict(tree, values, low, high):
    inside = np.isfinite(values).all(axis=1) & ((values>=low)&(values<=high)).all(axis=1)
    predictions = np.full(len(values),"UNKNOWN",dtype=object)
    if inside.any():
        predictions[inside] = tree.predict(values[inside])
    return predictions


def native_parity(out, rows, expected, names):
    compiler = shutil.which("g++")
    if compiler is None:
        raise RuntimeError("g++ is required for exported model parity")
    root = Path(__file__).resolve().parent.parent
    include = root/"firmware"/"RailGuard_V2"
    source = out/"model_parity.cpp"
    exe = out/"model_parity.exe"
    records = []
    for row, prediction in zip(rows,expected):
        values = [row.get(n) for n in NAMES]
        numbers = ",".join("NAN" if v is None else f"{float(v):.17e}f" for v in values)
        records.append(f"  {{ float x[] = {{{numbers}}}; if (strcmp(rg::modelLabel(rg::predictModel(x)), \"{prediction}\")) return 1; }}")
    source.write_text('#include "model.h"\n#include <cstring>\nint main(){\n'+"\n".join(records)+"\n}\n")
    try:
        subprocess.run([compiler,"-std=c++11","-I",str(include),str(source),"-o",str(exe)],check=True)
        subprocess.run([str(exe.resolve())],check=True)
    finally:
        exe.unlink(missing_ok=True)
    with (out/"model_vectors.csv").open("w",newline="",encoding="utf-8") as f:
        writer=csv.writer(f);writer.writerow(NAMES+["expected"])
        writer.writerows([[row.get(n) for n in NAMES]+[p] for row,p in zip(rows,expected)])


def baseline_comparison(rows,train_indices):
    """Train baseline only on known-normal train windows and replay EWMA per session."""
    by_motor={}
    for i in train_indices:
        r=rows[i]
        if r["label"]=="NORMAL":
            by_motor.setdefault(r["motor_setting"],[]).append(r)
    baselines={}
    for motor,group in by_motor.items():
        ratio=np.array([r["ratio"] for r in group]);rms=np.array([r["rms1"] for r in group])
        center=float(np.median(ratio));a=float(np.median(rms))
        baselines[motor]=(center,max(.02,1.4826*float(np.median(abs(ratio-center)))),
                          a,max(.25*a,3*1.4826*float(np.median(abs(rms-a)))))
    before=[];after=[];session=None
    ewma=None;warm=abnormal=stable=0;warning=False
    for row in rows:
        if session!=row["session_id"]:
            session=row["session_id"];ewma=None;warm=abnormal=stable=0;warning=False
        v1=row.get("v1_state")
        before.append("NORMAL" if v1=="NORMAL" else "DISCONNECTED" if v1=="ABNORMAL" else "UNKNOWN")
        base=baselines.get(row["motor_setting"])
        if base is None or not row["valid"] or abs(row["rms1"]-base[2])>base[3]:
            ewma=None;warm=abnormal=stable=0;after.append("UNKNOWN");continue
        ewma=row["ratio"] if ewma is None else .2*row["ratio"]+.8*ewma
        d=abs(ewma-base[0])/base[1];warm+=1
        if d>=3:
            abnormal+=1;stable=0
            if abnormal>=3:warning=True
        elif d<2:
            abnormal=0;stable+=1
            if stable>=4:warning=False
        else:abnormal=stable=0
        after.append("UNKNOWN" if warm<3 else "DISCONNECTED" if warning or v1=="ABNORMAL" else "UNKNOWN" if d>=3 else "NORMAL")
    return np.array(before),np.array(after)


def binary_metrics(y,prediction):
    truth=np.asarray(y)!="NORMAL"; p=np.asarray(prediction)
    positive=~np.isin(p,["NORMAL","UNKNOWN"]); known=p!="UNKNOWN"
    return {"n":len(p),"binary_f1":float(f1_score(truth,positive,average="macro",zero_division=0)),
            "unknown_rate":float(np.mean(~known)),
            "recall_anomaly":float(np.mean(positive[truth])) if truth.any() else None,
            "recall_disconnected_as_anomaly":float(np.mean(positive[np.asarray(y)=="DISCONNECTED"])) if (np.asarray(y)=="DISCONNECTED").any() else None,
            "false_alarm_normal":float(np.mean(positive[~truth])) if (~truth).any() else None}


def run(args):
    import glob
    paths = sorted({Path(p).resolve() for pattern in args.inputs for p in glob.glob(pattern)})
    if not paths:
        raise ValueError("No raw session CSV files matched. Collect physical sessions first.")
    out = Path(args.output).resolve()
    out.mkdir(parents=True,exist_ok=True)
    if any((out/name).exists() for name in ("model.h","model_meta.json","metrics.json")):
        raise ValueError("Training output already exists. Choose a new --output directory to preserve the previous run.")
    all_rows = list(windows(paths))
    if args.merge_loose:
        for row in all_rows:
            if row["label"]=="SEVERELY_LOOSE": row["label"]="LOOSE"
    fields=["session_id","setup_id","label","motor_setting","window_start_us","window_end_us","valid","v1_state","v1_ratio"]+NAMES
    with (out/"features.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(all_rows)
    rows = [r for r in all_rows if r["valid"] and r["label"] in CLASSES and all(r[n] is not None for n in ML_FFT)]
    y = np.array([r["label"] for r in rows]); groups=np.array([r["setup_id"] for r in rows])
    required = set(CLASSES)-({"SEVERELY_LOOSE"} if args.merge_loose else set())
    if set(y)!=required:
        raise ValueError(f"Missing valid labelled windows: {sorted(required-set(y))}")
    train,val,test = split_groups(y,groups)
    candidates = []
    for names in (ML_TIME,ML_FFT):
        x = np.array([[r[n] for n in names] for r in rows],dtype=np.float32)
        for depth in (3,4,5,6):
            tree = DecisionTreeClassifier(max_depth=depth,min_samples_leaf=5,class_weight="balanced",random_state=42)
            tree.fit(x[train],y[train])
            low = x[train].min(axis=0); high = x[train].max(axis=0)
            margin = np.maximum((high-low)*.05,1e-6)
            low,high = low-margin,high+margin
            p = ood_predict(tree,x[val],low,high)
            m = metrics(y[val],p)
            candidates.append((m["macro_f1"],-depth,len(names),tree,names,x,low,high,m))
    score,_,_,tree,names,x,low,high,validation = max(candidates,key=lambda item:item[:3])
    # Compare candidates and RF on validation before touching the held-out test.
    rf = RandomForestClassifier(n_estimators=16,max_depth=5,min_samples_leaf=5,random_state=42,class_weight="balanced")
    rf.fit(x[train],y[train])
    rf_val = metrics(y[val],rf.predict(x[val]))
    # Replay all physical windows in order, including invalid windows, before selecting test rows.
    physical=[r for r in all_rows if r["label"] in CLASSES]
    lookup={id(r):i for i,r in enumerate(physical)}
    train_positions=[lookup[id(rows[i])] for i in train]
    v1,ewma=baseline_comparison(physical,train_positions)
    val_positions=[lookup[id(rows[i])] for i in val];test_positions=[lookup[id(rows[i])] for i in test]
    base_val=binary_metrics(y[val],ewma[val_positions])
    selected=validation["binary_f1"]>=base_val["binary_f1"] and validation["macro_f1"]>=.70
    p = ood_predict(tree,x[test],low,high)
    results={
        "train_windows":len(train),"validation_windows":len(val),"test_windows":len(test),
        "split_groups":{"train":sorted(set(groups[train])),"validation":sorted(set(groups[val])),"test":sorted(set(groups[test]))},
        "validation":validation,"random_forest_validation":rf_val,"v1_ewma_validation":base_val,
        "validation_candidates":[{"max_depth":-c[1],"features":c[4],"metrics":c[8]} for c in candidates],
        "test":metrics(y[test],p),"test_by_session":session_metrics(rows,test,p),
        "unknown_rate":float(np.mean(p=="UNKNOWN")),"selected":selected,
        "v1_test":binary_metrics(y[test],v1[test_positions]),"v1_ewma_test":binary_metrics(y[test],ewma[test_positions]),
        "scope":"Same held-out windows for V1 median, EWMA and ML; independent physical transition latency requires timestamped trials",
    }
    for label, feature_set in (("ml_time_test",ML_TIME),("ml_time_fft_test",ML_FFT)):
        best=max((c for c in candidates if c[4]==feature_set),key=lambda c:c[:3])
        results[label]=metrics(y[test],ood_predict(best[3],best[5][test],best[6],best[7]))
    labels=sorted(set(y[test]) | set(p))
    with (out/"confusion.csv").open("w",newline="",encoding="utf-8") as f:
        writer=csv.writer(f);writer.writerow(["actual/predicted",*labels]);writer.writerows([[name,*row] for name,row in zip(labels,confusion_matrix(y[test],p,labels=labels))])
    (out/"metrics.json").write_text(json.dumps(results,indent=2),encoding="utf-8")
    write_manifest(out/"feature_manifest.json")
    identity="tree-"+hashlib.sha256(str(tree.tree_.threshold).encode()+str(names).encode()).hexdigest()[:12]
    meta={"id":identity,"feature_schema":SCHEMA,"features":names,"classes":tree.classes_.tolist(),
          "created_at":datetime.now(timezone.utc).isoformat(),"hypers":tree.get_params(),
          "train_sessions":sorted({rows[i]["session_id"] for i in train}),"ood_min":low.tolist(),"ood_max":high.tolist(),
          "metrics":results}
    (out/"model_meta.json").write_text(json.dumps(meta,indent=2),encoding="utf-8")
    if not selected:
        print("Validation gate failed. ML stays UNAVAILABLE; see metrics.json.")
        return
    (out/"model.h").write_text(cpp_header(tree,names,low,high,identity),encoding="utf-8")
    checks=test[:min(100,len(test))]
    native_parity(out,[rows[i] for i in checks],ood_predict(tree,x[checks],low,high),names)
    if args.install:
        shutil.copyfile(out/"model.h",Path(__file__).resolve().parent.parent/"firmware"/"RailGuard_V2"/"model.h")
    print(f"{identity}: validation and independent test saved; C++ parity passed. Installed={args.install}")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs",nargs="+",help="Raw CSV paths or glob patterns")
    parser.add_argument("--output",default="data/training")
    parser.add_argument("--merge-loose",action="store_true")
    parser.add_argument("--install",action="store_true",help="Install selected and parity-tested model into firmware")
    run(parser.parse_args())
