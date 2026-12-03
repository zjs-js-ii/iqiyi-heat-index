import json
import sys

sys.stdout.reconfigure(encoding="utf-8")

d = json.load(open("probe/api/15.json", encoding="utf-8"))

# 收集所有出现过的叶子字段及其示例
fields = {}


def walk(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                walk(v)
            else:
                if k not in fields and v not in (None, "", 0, 0.0, False):
                    fields[k] = v
    elif isinstance(obj, list):
        for v in obj:
            walk(v)


walk(d)

interesting = [
    k
    for k in fields
    if any(
        s in k.lower()
        for s in ("play", "hot", "score", "like", "fav", "collect", "comment",
                  "danmaku", "publish", "release", "time", "date", "duration",
                  "title", "tag", "page_url", "desc", "year", "episode", "update")
    )
]
print("=== 可能相关的字段 ===")
for k in sorted(interesting):
    v = str(fields[k])[:80]
    print(f"{k} = {v}")

print()
print("=== 所有字段（共%d个）===" % len(fields))
for k in sorted(fields):
    print(k, "=", str(fields[k])[:60].replace("\n", " "))
