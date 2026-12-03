"""把采集结果 CSV 写入 MySQL。

用法：
    # 首次：建库建表
    python storage_mysql.py --init-db

    # 导入最近一次 CSV
    python storage_mysql.py

    # 指定文件
    python storage_mysql.py --csv output/iqiyi_首页_20261203_153856.csv

    # 只打印将要执行的 SQL，不连接数据库
    python storage_mysql.py --dry-run

设计要点：
    1. 以 (platform, video_id, crawl_date) 为唯一键，重复导入同一天的数据会覆盖
       而不是产生重复行，任务重跑是幂等的。
    2. 原始 JSON 存 raw_json 列，业务字段用于查询，原始数据用于回溯。
    3. 每 500 条一批 executemany，减少网络往返。
    4. 写入失败不影响采集本身：iqiyi_home.py 会捕获异常并继续输出本地文件。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCHEMA_PATH = ROOT / "docs" / "schema.sql"

try:
    import pymysql
except ImportError:  # 允许在没装依赖的机器上查看 --help / --dry-run
    pymysql = None

# CSV 中文列名 -> MySQL 列名
COLUMN_MAP = {
    "批次ID": "batch_id",
    "采集时间": "crawl_time",
    "平台": "platform",
    "列表排名": "list_rank",
    "热度排名": "heat_rank",
    "昨日排名": "prev_rank",
    "排名变化": "rank_change",
    "视频ID": "video_id",
    "标题": "title",
    "描述": "description",
    "模块": "module",
    "热度值": "hot_score",
    "热度等级": "hot_score_level",
    "播放量": "play_count",
    "点赞量": "like_count",
    "收藏量": "favorite_count",
    "评论量": "comment_count",
    "讨论数": "discuss_count",
    "弹幕量": "danmaku_count",
    "评分": "rating",
    "社交评分": "social_rating",
    "发布时间": "publish_date",
    "发布天数": "age_days",
    "年份": "year",
    "标签": "tags",
    "时长分钟": "duration_min",
    "热度指数": "heat_index",
    "数据完整度": "data_coverage",
    "置信度": "confidence",
    "详情页采集": "detail_status",
    "详情页": "page_url",
    "封面": "cover_url",
}

INT_COLUMNS = {
    "list_rank", "heat_rank", "prev_rank", "rank_change", "hot_score",
    "hot_score_level", "play_count", "like_count", "favorite_count",
    "comment_count", "discuss_count", "danmaku_count", "age_days", "year",
}
FLOAT_COLUMNS = {"rating", "social_rating", "duration_min", "heat_index", "data_coverage"}

# 与 docs/schema.sql 的列顺序保持一致；顺序固定，SQL 才能复用
DB_COLUMNS = [
    "platform", "batch_id", "crawl_date", "crawl_time", "video_id",
    "title", "description", "page_url", "module",
    "list_rank", "heat_rank", "prev_rank", "rank_change",
    "hot_score", "hot_score_level", "play_count", "like_count",
    "favorite_count", "comment_count", "discuss_count", "danmaku_count",
    "rating", "social_rating", "publish_date", "age_days", "year",
    "tags", "duration_min", "is_vip", "heat_index", "data_coverage",
    "confidence", "detail_status", "cover_url", "raw_json",
]


# --------------------------------------------------------------------------
# 类型转换
# --------------------------------------------------------------------------
def _text(v) -> str | None:
    s = "" if v is None else str(v).strip()
    return s or None


def _int(v) -> int | None:
    s = _text(v)
    if s is None:
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def _float(v) -> float | None:
    s = _text(v)
    if s is None:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _date(v) -> str | None:
    """把 2026-9-1 这类非补零日期统一成 2026-09-01，避免 MySQL 严格模式报错。"""
    s = _text(v)
    if not s:
        return None
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if not m:
        return None
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"


def _crawl_date(crawl_time: str | None) -> str:
    if crawl_time and re.match(r"\d{4}-\d{2}-\d{2}", crawl_time):
        return crawl_time[:10]
    return datetime.now().strftime("%Y-%m-%d")


# --------------------------------------------------------------------------
# 读取与转换
# --------------------------------------------------------------------------
def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def load_raw_map(csv_path: Path) -> dict[str, str]:
    """读取同名 JSONL，建立 视频ID -> 原始 JSON 字符串 的映射。"""
    jsonl = csv_path.with_suffix(".jsonl")
    if not jsonl.exists():
        return {}
    result: dict[str, str] = {}
    with jsonl.open(encoding="utf-8") as f:
        for line in f:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            raw = record.get("raw") or {}
            url = record.get("source_url") or raw.get("page_url") or ""
            m = re.search(r"/v_([a-z0-9]+)", url)
            if not m:
                continue
            result[m.group(1)] = json.dumps(record, ensure_ascii=False)
    return result


def to_db_row(row: dict, raw_map: dict[str, str]) -> dict:
    """把一行 CSV 转成 DB_COLUMNS 对应的 dict。"""
    out: dict = {}
    for cn, en in COLUMN_MAP.items():
        value = row.get(cn)
        if en in INT_COLUMNS:
            out[en] = _int(value)
        elif en in FLOAT_COLUMNS:
            out[en] = _float(value)
        elif en == "publish_date":
            out[en] = _date(value)
        elif en == "crawl_time":
            out[en] = _text(value)
        else:
            out[en] = _text(value)

    out["is_vip"] = 1 if str(row.get("会员", "")).strip() == "是" else 0
    out["crawl_date"] = _crawl_date(out.get("crawl_time"))
    out["raw_json"] = raw_map.get(out.get("video_id") or "")
    return {col: out.get(col) for col in DB_COLUMNS}


# --------------------------------------------------------------------------
# SQL
# --------------------------------------------------------------------------
def upsert_sql() -> str:
    cols = ", ".join(f"`{c}`" for c in DB_COLUMNS)
    placeholders = ", ".join(["%s"] * len(DB_COLUMNS))
    updates = ", ".join(
        f"`{c}` = VALUES(`{c}`)"
        for c in DB_COLUMNS
        if c not in ("platform", "video_id", "crawl_date")
    )
    return (
        f"INSERT INTO video_heat_snapshot ({cols}) VALUES ({placeholders}) "
        f"ON DUPLICATE KEY UPDATE {updates}"
    )


def load_schema_statements() -> list[str]:
    """读取 docs/schema.sql，去掉注释后按分号切分。"""
    if not SCHEMA_PATH.exists():
        raise FileNotFoundError(f"找不到表结构文件: {SCHEMA_PATH}")
    lines = [
        line for line in SCHEMA_PATH.read_text(encoding="utf-8").splitlines()
        if not line.strip().startswith("--")
    ]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def connect(cfg: dict, with_db: bool = True):
    if pymysql is None:
        raise RuntimeError("未安装 PyMySQL，请先执行: pip install PyMySQL")
    d = cfg.get("database") or {}
    kwargs = {
        "host": d.get("host", "127.0.0.1"),
        "port": int(d.get("port", 3306)),
        "user": d.get("user", "root"),
        "password": d.get("password", ""),
        "charset": "utf8mb4",
        "autocommit": False,
        "connect_timeout": 10,
    }
    if with_db:
        kwargs["database"] = d.get("database", "iqiyi_heat")
    return pymysql.connect(**kwargs)


def init_db(cfg: dict) -> None:
    """建库 + 建表。需要账号有 CREATE 权限。"""
    d = cfg.get("database") or {}
    db_name = d.get("database", "iqiyi_heat")
    if not re.fullmatch(r"[A-Za-z0-9_]+", db_name):
        raise ValueError(f"数据库名不合法: {db_name}")

    conn = connect(cfg, with_db=False)
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
    finally:
        conn.close()

    conn = connect(cfg)
    try:
        with conn.cursor() as cur:
            for stmt in load_schema_statements():
                cur.execute(stmt)
        conn.commit()
    finally:
        conn.close()


def upsert_batch(conn, rows: list[dict]) -> None:
    """写批次表，同一 batch_id 重跑时更新而不是报错。"""
    if not rows:
        return
    first = rows[0]
    sql = """
        INSERT INTO crawl_batch
            (batch_id, platform, started_at, finished_at, total_items, success_items, status)
        VALUES (%s, %s, %s, %s, %s, %s, 'success')
        ON DUPLICATE KEY UPDATE
            finished_at = VALUES(finished_at),
            total_items = VALUES(total_items),
            success_items = VALUES(success_items),
            status = VALUES(status)
    """
    with conn.cursor() as cur:
        cur.execute(sql, (
            first["batch_id"],
            first["platform"],
            first["crawl_time"],
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            len(rows),
            len(rows),
        ))


def insert_rows(conn, rows: list[dict], batch_size: int = 500) -> None:
    sql = upsert_sql()
    values = [[row[col] for col in DB_COLUMNS] for row in rows]
    with conn.cursor() as cur:
        for start in range(0, len(values), batch_size):
            cur.executemany(sql, values[start:start + batch_size])


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def import_csv(csv_path: Path, cfg: dict, dry_run: bool = False,
               batch_size: int = 500) -> int:
    """把 CSV 导入 MySQL，返回导入条数。

    dry_run=True 时不连接数据库，只打印 SQL 和样例，用于检查字段映射。
    """
    if not csv_path.exists():
        raise FileNotFoundError(f"找不到 CSV: {csv_path}")

    csv_rows = read_csv(csv_path)
    raw_map = load_raw_map(csv_path)
    db_rows = [to_db_row(row, raw_map) for row in csv_rows]

    if dry_run:
        print(f"CSV: {csv_path.name}")
        print(f"行数: {len(db_rows)}，其中带原始 JSON 的 {sum(1 for r in db_rows if r['raw_json'])} 条")
        print(f"目标库: {(cfg.get('database') or {}).get('database', 'iqiyi_heat')}")
        print("\n--- SQL ---")
        print(upsert_sql())
        print("\n--- 第一行 ---")
        for k, v in db_rows[0].items():
            preview = str(v)
            if k == "raw_json" and preview:
                preview = preview[:120] + "..."
            print(f"  {k:16s} = {preview}")
        return len(db_rows)

    conn = connect(cfg)
    try:
        upsert_batch(conn, db_rows)
        insert_rows(conn, db_rows, batch_size)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(db_rows)


def find_latest_csv() -> Path:
    files = sorted((ROOT / "output").glob("iqiyi_首页_*.csv"))
    if not files:
        raise FileNotFoundError("output/ 下没有找到 iqiyi_首页_*.csv")
    return files[-1]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="把采集 CSV 写入 MySQL")
    ap.add_argument("--csv", help="CSV 路径，默认取最新一份")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--init-db", action="store_true", help="建库建表后再导入")
    ap.add_argument("--dry-run", action="store_true", help="只打印 SQL，不连数据库")
    ap.add_argument("--batch-size", type=int, default=500)
    args = ap.parse_args()

    cfg = json.loads((ROOT / args.config).read_text(encoding="utf-8"))
    csv_path = Path(args.csv) if args.csv else find_latest_csv()

    if args.init_db and not args.dry_run:
        init_db(cfg)
        print("建库建表完成")

    count = import_csv(csv_path, cfg, dry_run=args.dry_run,
                       batch_size=args.batch_size)
    if args.dry_run:
        print(f"\n[dry-run] 不会写入数据库，共 {count} 条待导入")
    else:
        print(f"已写入 {count} 条到 {cfg['database']['database']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
