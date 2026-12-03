import json
import sys
from collections import Counter
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

KEYS = ("like", "fav", "collect", "comment", "danmaku", "play", "hot",
        "score", "publish", "release", "share", "view", "trend", "rank")

counts = Counter()
samples = {}
files = sorted(Path("probe/api").glob("*.json"))
parsed = []

for f in files:
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        continue
    parsed.append((f.name, d))

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                lk = k.lower()
                if any(s in lk for s in KEYS):
                    counts[k] += 1
                    if isinstance(v, (int, float, str)) and k not in samples:
                        samples[k] = (f.name, v)
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(d)

print("=== 指标类字段出现次数 ===")
for k, c in counts.most_common(50):
    print(f"{c:6d}  {k:28s}  sample={samples.get(k)}")

print()
print("=== 各接口条数 ===")
for name, d in parsed:
    n = None
    if isinstance(d, dict):
        for k in ("items", "data", "list", "cards"):
            if k in d and isinstance(d[k], list):
                n = len(d[k])
                break
    print(name, "top=", list(d.keys())[:5] if isinstance(d, dict) else type(d), "n=", n)
