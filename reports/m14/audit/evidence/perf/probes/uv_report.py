import json, sys, glob
from collections import defaultdict
R = "<audit-evidence>/perf/results/"
for f in sorted(glob.glob(R + "uv_S*.jsonl")):
    print("##", f.split("/")[-1])
    g = defaultdict(list)
    for line in open(f):
        r = json.loads(line)
        if r["mode"] == "warmup":
            print(f"  {r['label']}: warm-up (cold) {r['batch_s']} s {r['outcomes']}")
            continue
        g[(r["label"], r["mode"], r["c"])].append(r)
    print("  | label | mode | c | n | lat max s | health max s | doc max s | server CPU s | RSS MB | outcomes | loadavg(1m) |")
    for (label, mode, c), rs in sorted(g.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        lat = [x for r in rs for x in r["latencies_s"]]
        print(f"  | {label} | {mode} | {c} | {len(lat)} | {max(lat):.2f} | {max(r['health_max_s'] for r in rs):.2f} | {max(r['doc_max_s'] for r in rs):.2f} | "
              f"{'/'.join(str(r['server_cpu_s']) for r in rs)} | {max(r['rss_peak_mb'] for r in rs):.0f} | {sorted(set(o[:40] for r in rs for o in r['outcomes']))} | "
              f"{'/'.join(str(r['loadavg_before'][0]) for r in rs)} |")
