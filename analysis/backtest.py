"""Replay recorded 500 ms RMS windows; no physical ground truth is inferred."""
import argparse
import csv
from collections import Counter, defaultdict, deque
from pathlib import Path
from statistics import median
import json
import math

ENTER, EXIT, MIN = .45, .55, .30
METHODS = ('Median 5', 'Median 3', 'Consecutive', 'EWMA', 'Hysteresis + consecutive')


def number(row, key):
    try:
        x = float(row.get(key, ''))
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None


def valid_ratio(row):
    if row['status'] in ('SENSOR_ERROR', 'CLIPPED'):
        return None
    if any(row.get(key, '').lower() == 'false' for key in ('sensor1_ok', 'sensor2_ok')):
        return None
    a, b = number(row, 'a1'), number(row, 'a2')
    if a is None or b is None or a < MIN:
        return None
    # Reuse logged ratio to reproduce rounding in the existing firmware.
    value = number(row, 'ratio')
    return value if value is not None else b / (a + 1e-6)


def consecutive(previous, row):
    return previous is not None and previous['boot_id'] == row['boot_id'] and int(row['sequence']) == int(previous['sequence']) + 1


def split_runs(rows):
    runs, run, previous = [], [], None
    for row in rows:
        ratio = valid_ratio(row)
        if ratio is None or not consecutive(previous, row):
            if run:
                runs.append(run)
            run = []
        if ratio is not None:
            run.append(ratio)
        previous = row
    if run:
        runs.append(run)
    return runs


def evaluate(rows, method):
    classified = alarms = transitions = alarm_runs = 0
    delays, values, previous = [], deque(maxlen=5 if method == 'Median 5' else 3), None
    latched = False
    low = high = 0
    ewma = None
    run_index = 0
    first_low = None
    run_has_alarm = False
    prior_state = None
    prior_alarm = False
    for row in rows:
        adjacent = consecutive(previous, row)
        if not adjacent:
            # Missing observations make persistence and the prior latch unknowable.
            latched = prior_alarm = False
            prior_state = None
        ratio = valid_ratio(row)
        if not adjacent or ratio is None:
            values.clear()
            ewma = None
            low = high = run_index = 0
            first_low = None
            run_has_alarm = False
        previous = row
        if ratio is None:
            status = row['status']
            if status not in ('SENSOR_ERROR', 'CLIPPED'):
                a, b = number(row, 'a1'), number(row, 'a2')
                status = ('UNCERTAIN' if method == METHODS[4] and a is not None and b is not None
                          and a < MIN <= b else 'NO_VIBRATION')
            if method != METHODS[4]:
                latched = False
        else:
            run_index += 1
            if ratio < ENTER and first_low is None:
                first_low = run_index
            if method in METHODS[:2]:
                values.append(ratio)
                status = ('ABNORMAL' if median(values) < ENTER else 'NORMAL') if len(values) == values.maxlen else 'WARMING_UP'
                latched = status == 'ABNORMAL'
            elif method == 'EWMA':
                ewma = ratio if ewma is None else .4 * ratio + .6 * ewma
                latched = ewma < ENTER
                status = 'ABNORMAL' if latched else 'NORMAL'
            else:
                low = low + 1 if ratio < ENTER else 0
                if method == METHODS[4]:
                    high = high + 1 if ratio >= EXIT else 0
                    if low >= 2:
                        latched = True
                    elif high >= 2:
                        latched = False
                else:
                    latched = low >= 2
                status = 'ABNORMAL' if latched else ('SUSPECT' if low else 'NORMAL')
            if status in ('NORMAL', 'ABNORMAL'):
                classified += 1
            if latched and not run_has_alarm:
                alarm_runs += 1
                run_has_alarm = True
        if latched and not prior_alarm:
            alarms += 1
            if first_low is not None and ratio is not None:
                delays.append((run_index - first_low + 1) * 500)
        if status in ('SENSOR_ERROR', 'CLIPPED'):
            prior_state = None
        else:
            if prior_state is not None and status != prior_state:
                transitions += 1
            prior_state = status
        prior_alarm = latched
    denominator = sum(row['status'] not in ('SENSOR_ERROR', 'CLIPPED') for row in rows)
    ratio_count = sum(valid_ratio(row) is not None for row in rows)
    return dict(method=method, observed_runs_with_alarm=alarm_runs, alarm_entries=alarms,
                classified_windows=classified, classified_pct=round(100*classified/max(1,denominator),2),
                classified_ratio_pct=round(100*classified/max(1,ratio_count),2),
                observed_latency_median_ms=median(delays) if delays else None,
                state_transitions=transitions)


def analyze(path, out):
    with path.open(encoding='utf-8-sig', newline='') as handle:
        rows = list(csv.DictReader(handle))
    boots = defaultdict(list)
    for row in rows:
        boots[row['boot_id']].append(row)
    groups = defaultdict(list)
    details = []
    for boot, batch in boots.items():
        explicit = {r.get('algorithm_version') for r in batch if r.get('algorithm_version')}
        old_shape = boot.count('-') == 2 and all((number(r, 'overruns') or 0) <= 100 for r in batch)
        group = ('logged-' + next(iter(explicit))) if len(explicit) == 1 else ('legacy-compatible' if old_shape and not explicit else 'other-or-unknown')
        groups[group].extend(sorted(batch, key=lambda x: int(x['sequence'])))
        details.append(dict(boot_id=boot, group=group, rows=len(batch),
                            sensor_error=sum(r['status']=='SENSOR_ERROR' for r in batch),
                            clipped=sum(r['status']=='CLIPPED' for r in batch),
                            max_overruns=max(number(r,'overruns') or 0 for r in batch)))
    out.mkdir(parents=True, exist_ok=True)
    results, summary = [], {'total_rows':len(rows),'reported_status':dict(Counter(r['status'] for r in rows)), 'groups':{}}
    for group, batch in groups.items():
        runs = split_runs(batch)
        summary['groups'][group] = dict(rows=len(batch),
            non_sensor_error=sum(r['status'] != 'SENSOR_ERROR' for r in batch),
            non_error_unclipped=sum(r['status'] not in ('SENSOR_ERROR','CLIPPED') for r in batch),
            ratio_windows=sum(map(len,runs)), observed_runs=len(runs),
            runs_under_5=sum(len(r)<5 for r in runs),
            a1_low_a2_high=sum(r['status']=='NO_VIBRATION' and number(r,'a1') is not None and number(r,'a2') is not None and number(r,'a1')<MIN<=number(r,'a2') for r in batch))
        # Do not interpret newer sliding-window telemetry as 500 ms nonoverlapping data.
        if not group.startswith('logged-'):
            results.extend(dict(group=group, **evaluate(batch, method)) for method in METHODS)
    for name, data in [('results.csv', results), ('boots.csv', details)]:
        if data:
            with (out/name).open('w',newline='',encoding='utf-8') as handle:
                writer=csv.DictWriter(handle,fieldnames=list(data[0]))
                writer.writeheader()
                writer.writerows(data)
    (out/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    print(json.dumps(summary,indent=2))
    for result in results:
        print(result)
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    subset = [r for r in results if r['group']=='legacy-compatible']
    if subset:
        fig, axes = plt.subplots(2, 1, figsize=(10, 8), layout='constrained')
        labels = [r['method'] for r in subset]
        for ax, field, title in [(axes[0], 'observed_runs_with_alarm', 'Observed vibration sequences with alarm'),
                                 (axes[1], 'classified_ratio_pct', 'Classified ratio windows (%)')]:
            bars=ax.bar(labels, [r[field] for r in subset], color=['#8494a7','#8494a7','#198f90','#c68a36','#356bb1'])
            ax.bar_label(bars, padding=3)
            ax.margins(y=.15)
            ax.set_title(title)
            ax.tick_params(axis='x',labelrotation=12)
            ax.spines[['top','right']].set_visible(False)
        fig.suptitle('V1 offline replay — no independent fault labels')
        fig.savefig(out/'comparison.png',dpi=150)
        plt.close(fig)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv',type=Path)
    parser.add_argument('--out',type=Path,default=Path(__file__).with_name('results'))
    args=parser.parse_args()
    analyze(args.csv,args.out)
