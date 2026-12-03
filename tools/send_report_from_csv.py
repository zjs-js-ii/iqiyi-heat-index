"""从最近一次 CSV 重新生成日报并推送，用于手动补发/测试邮件。"""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from notify import notify  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")


def main() -> int:
    csv_path = sorted((ROOT / "output").glob("iqiyi_首页_*.csv"))[-1]
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8-sig")))
    for r in rows:
        for key in ("热度排名", "热度值", "讨论数"):
            r[key] = int(r[key]) if r.get(key) else None
        for key in ("热度指数", "评分"):
            r[key] = float(r[key]) if r.get(key) else None

    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    m = __import__("re").search(r"(\d{8})_(\d{6})", csv_path.name)
    if not m:
        raise SystemExit(f"无法从文件名解析日期: {csv_path.name}")
    d = m.group(1)
    date_str = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    result = notify(rows, cfg, ROOT / "output", date_str,
                    int(cfg.get("notify", {}).get("top_n", 10)))
    print(f"来源: {csv_path.name}  结果: {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
