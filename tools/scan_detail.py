import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

KEYS = ("hot_score", "hotScore", "discuss", "comment", "like", "collect",
        "favorite", "playCount", "play_cnt", "danmaku", "heat", "score")

for f in sorted(Path("probe/detail2").glob("*.json")):
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        continue
    found = []

    def walk(o, path=""):
        if isinstance(o, dict):
            for k, v in o.items():
                if k.lower() in [x.lower() for x in KEYS] and not isinstance(v, (dict, list)):
                    if v not in (0, "", None):
                        found.append((path + "/" + k, v))
                walk(v, path + "/" + k)
        elif isinstance(o, list):
            for i, v in enumerate(o[:3]):
                walk(v, path + f"[{i}]")

    walk(data)
    if found:
        print("==", f.name, "==")
        for p, v in found[:12]:
            print("  ", p[-90:], "=", str(v)[:60])
