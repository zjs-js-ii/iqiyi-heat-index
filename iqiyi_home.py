"""爱奇艺首页热度指数采集器。

一、它解决什么问题
    爱奇艺网页端不提供"播放量"接口（2018 年起改为内容热度值），首页推荐流
    又是纯前端渲染。本项目用真实浏览器打开首页，拦截页面自己发出的数据接口，
    拿到每张视频卡片的公开指标，补采详情页后计算综合热度指数，输出 CSV 和日报。

二、数据流
    1. collect_responses  打开首页并滚动，捕获 mesh.if.iqiyi.com 的 JSON 响应
    2. parsed_items       从响应里递归找出"视频卡片"对象
    3. unique_items       按视频 ID 去重，并把分散在不同模块里的字段合并
    4. build_records      统一成业务字段（中文列名，直接给 Excel 用）
    5. enrich_details     对缺热度值的条目逐条打开详情页补采（带缓存、可续跑）
    6. compute_heat       归一化 + 加权 + 时间衰减 + 数据完整度惩罚
    7. apply_rank_change  和上一次采集对比，算出名次变化
    8. write_outputs      写 CSV（utf-8-sig）和 JSONL（原始数据 + 来源）
    9. notify             生成日报，按配置发邮件或企业微信

三、关键设计决策
    - 固定 .browser-profile：设备 ID 和 Cookie 跨天不变，推荐流才可比
    - 拦截网络响应而不是解析 DOM：拿到的是结构化 JSON，字段稳定、可追溯
    - 去重时合并字段：同一视频在焦点图、瀑布流里各出现一次，合并后信息最全
    - 缺失指标不补 0：权重只在真实存在的指标上重新归一，并输出"数据完整度"
    - 详情页按天缓存：中断可续跑，避免重复请求
    - 请求间隔 + 资源拦截：控制频率，不下载视频和图片

用法：
    python iqiyi_home.py                    # 完整采集
    python iqiyi_home.py --dry-run          # 用 probe/api 里的样本离线测试
    python iqiyi_home.py --no-detail        # 只采首页卡片
    python iqiyi_home.py --refresh-details  # 忽略当天详情页缓存

输出：
    output/iqiyi_首页_YYYYMMDD_HHMMSS.csv   （utf-8-sig，Excel 可直接打开）
    output/iqiyi_首页_YYYYMMDD_HHMMSS.jsonl （每条原始数据 + 来源接口）
    output/日报_YYYYMMDD.md / .html          （Top N 摘要）
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 首页接口里可能承载视频卡片的响应地址特征
FEED_API = re.compile(r"mesh\.if\.iqiyi\.com/portal/lw/.+/(channel|card)/", re.I)

# 详情页在浏览器里一次性取出三个指标，避免多次往返和重复等待
DETAIL_EXTRACT_JS = """() => {
    const txt = s => {
        const e = document.querySelector(s);
        return e ? (e.innerText || '').trim() : '';
    };
    let discuss = '';
    for (const t of document.querySelectorAll('[class*="tabMenu_tabItem"]')) {
        const s = (t.innerText || '').trim();
        if (s.startsWith('讨论')) {
            const m = s.match(/讨论\\s*([\\d.]+\\s*[wW万]?)/);
            if (m) { discuss = m[1]; break; }
        }
    }
    return {
        heat: txt('[class*="meta_tagHeat"]'),
        score: txt('[class*="meta_tagScore"]'),
        discuss,
    };
}"""


def block_heavy_resources(route) -> None:
    """拦截图片/视频/字体，详情页正文是文本，没必要下载几百 MB 媒体。"""
    req = route.request
    if req.resource_type in ("image", "media", "font"):
        return route.abort()
    if re.search(r"\.(ts|mp4|m3u8|flv|m4s)(\?|$)", req.url):
        return route.abort()
    return route.continue_()


def extract_detail_from_page(page, timeout_ms: int = 3500) -> dict:
    """从已打开的详情页提取热度值、评分、讨论数。

    返回 {"hot": int|None, "score": float|None, "discuss": int|None}。
    页面结构变化时返回全 None，由调用方决定降级策略。
    """
    try:
        page.wait_for_selector('[class*="meta_tagHeat"]', timeout=timeout_ms)
    except Exception:
        # 没有热度元素是正常情况（微短剧、老片等），继续尝试评分和讨论
        pass
    try:
        info = page.evaluate(DETAIL_EXTRACT_JS)
    except Exception:
        return {"hot": None, "score": None, "discuss": None}
    return {
        "hot": parse_cn_number(info.get("heat", "")),
        "score": parse_score(info.get("score", "")),
        "discuss": parse_cn_number(info.get("discuss", "")),
    }


# --------------------------------------------------------------------------
# 采集
# --------------------------------------------------------------------------
def open_context(p, cfg: dict):
    """打开浏览器上下文；配置了 user_data_dir 时复用固定身份。

    支持可选的代理配置，便于接 IP 代理池：
        "proxy": {"server": "http://1.2.3.4:8080",
                  "username": "user", "password": "pass"}
    """
    proxy_cfg = cfg.get("proxy") or {}
    launch_kwargs: dict = {}
    if proxy_cfg.get("server"):
        proxy = {"server": proxy_cfg["server"]}
        if proxy_cfg.get("username"):
            proxy["username"] = proxy_cfg["username"]
        if proxy_cfg.get("password"):
            proxy["password"] = proxy_cfg["password"]
        launch_kwargs["proxy"] = proxy

    if cfg.get("user_data_dir"):
        ctx = p.chromium.launch_persistent_context(
            str(ROOT / cfg["user_data_dir"]),
            headless=cfg.get("headless", True),
            user_agent=UA,
            viewport={"width": 1440, "height": 900},
            **launch_kwargs,
        )
        return ctx, None
    browser = p.chromium.launch(headless=cfg.get("headless", True), **launch_kwargs)
    ctx = browser.new_context(user_agent=UA, viewport={"width": 1440, "height": 900})
    return ctx, browser


def collect_responses(cfg: dict) -> list[dict]:
    """打开爱奇艺首页，滚动加载，返回所有 JSON 接口响应。"""
    from playwright.sync_api import sync_playwright

    responses: list[dict] = []
    target = int(cfg.get("target_count", 100))

    with sync_playwright() as p:
        ctx, browser = open_context(p, cfg)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        def on_response(resp):
            try:
                if "json" not in resp.headers.get("content-type", "").lower():
                    return
                if not FEED_API.search(resp.url):
                    return
                body = resp.text()
                if len(body) > 8_000_000:
                    return
                responses.append({"url": resp.url, "body": body,
                                  "captured_at": datetime.now().isoformat(timespec="seconds")})
            except Exception:  # 响应体读不到就跳过
                pass

        page.on("response", on_response)
        page.goto(cfg["homepage_url"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(int(cfg.get("wait_ms", 1500)))

        stagnant = 0
        for i in range(int(cfg.get("max_scrolls", 25))):
            before = len(unique_items(parsed_items(responses)))
            page.mouse.wheel(0, int(cfg.get("scroll_px", 1500)))
            page.wait_for_timeout(int(cfg.get("wait_ms", 1500)) + random.randint(0, 400))
            after = len(unique_items(parsed_items(responses)))
            print(f"  滚动 {i + 1}: 已拿到 {after} 条")
            # 多收 20%：重复出现的卡片会补全指标
            if after >= target * 1.2:
                break
            stagnant = stagnant + 1 if after == before else 0
            if stagnant >= 3:
                print("  页面不再加载新的卡片，停止滚动")
                break

        ctx.close()
        if browser:
            browser.close()
    return responses


# --------------------------------------------------------------------------
# 解析
# --------------------------------------------------------------------------
def parsed_items(responses: Iterable[dict]) -> list[dict]:
    """从接口响应里递归找出视频卡片对象。"""
    out = []
    for resp in responses:
        try:
            data = json.loads(resp["body"])
        except Exception:
            continue
        for node, module in walk_cards(data):
            item = dict(node)
            item["_api"] = resp["url"]
            item["_module"] = module
            out.append(item)
    return out


def walk_cards(node: Any, module: str = "") -> Iterable[tuple[dict, str]]:
    """深度优先遍历响应 JSON，产出所有视频卡片及所属模块名。

    爱奇艺卡片可能嵌在 items[].video[].data[]、card_slots[].data[] 等
    任意层级，因此不写死路径，而是按"长得像视频卡片"来判断，结构变化时
    仍有一定容错能力。
    """
    if isinstance(node, dict):
        cur_module = module or str(node.get("block_id") or node.get("card_source") or "")
        if is_video_card(node):
            yield node, cur_module
        for v in node.values():
            yield from walk_cards(v, cur_module)
    elif isinstance(node, list):
        for v in node:
            yield from walk_cards(v, module)


def is_video_card(node: dict) -> bool:
    """判断一个 dict 是否是视频卡片：有详情页链接、标题，并带任一业务字段。"""
    url = node.get("page_url") or ""
    if not re.search(r"/v_[a-z0-9]+", url):
        return False
    title = node.get("title") or node.get("display_name") or node.get("name")
    if not title:
        return False
    return any(k in node for k in ("tv_id", "album_id", "hot_score", "playCnt", "recom_score"))


def unique_items(items: list[dict]) -> list[dict]:
    """按视频 ID 去重并合并字段：同一视频在不同接口里出现时，保留最完整的一份。"""
    merged: dict[str, dict] = {}
    order: list[str] = []
    metric_keys = ("hot_score", "playCnt", "hot_score_level", "recom_score",
                   "sns_score", "qiyiPublishDate", "duration", "isVip")
    for it in items:
        key = video_id(it) or it.get("page_url")
        if not key:
            continue
        if key not in merged:
            merged[key] = dict(it)
            order.append(key)
            continue
        dst = merged[key]
        for k, v in it.items():
            if k.startswith("_"):
                continue
            if k in metric_keys:
                old = to_float(dst.get(k))
                new = to_float(v)
                if new is not None and (old is None or new > old):
                    dst[k] = v
            elif not dst.get(k) and v not in (None, "", 0, []):
                dst[k] = v
    return [merged[k] for k in order]


def video_id(it: dict) -> str:
    """从详情页 URL 中提取视频 ID，例如 /v_1abc2def.html -> 1abc2def。"""
    m = re.search(r"/v_([a-z0-9]+)", it.get("page_url", ""))
    return m.group(1) if m else ""


def to_int(v) -> int | None:
    """转成正整数；0、空值、非法值统一返回 None。

    爱奇艺接口用 0 表示"未公开/不适用"，如果当成真实 0 参与归一化，
    会把有效数据压到极端值，所以这里直接把 0 视为缺失。
    """
    if v is None or v == "":
        return None
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def to_float(v) -> float | None:
    """转成正浮点数；0、空值、非法值统一返回 None（理由同 to_int）。"""
    if v is None or v == "":
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def parse_cn_number(text: str) -> int | None:
    """把 '90.9w' / '1.2万' / '9379' 解析成整数。"""
    if not text:
        return None
    s = str(text).strip().replace(",", "").replace(" ", "")
    m = re.match(r"(\d+(?:\.\d+)?)([wW万]|亿)?", s)
    if not m:
        return None
    n = float(m.group(1))
    unit = m.group(2)
    if unit in ("w", "W", "万"):
        n *= 10_000
    elif unit == "亿":
        n *= 100_000_000
    return int(n)


def parse_score(text: str) -> float | None:
    """从 '8.2\\n分' 里取评分。"""
    if not text:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", str(text))
    if not m:
        return None
    v = float(m.group(1))
    return v if 0 < v <= 10 else None


def publish_date(it: dict) -> tuple[str, int | None]:
    """返回 (日期字符串, 距今天数)。"""
    ms = to_int(it.get("qiyiPublishDate"))
    if not ms:
        s = str(it.get("showDate") or "")
        if re.match(r"\d{4}-\d{1,2}-\d{1,2}", s):
            ms = int(datetime.strptime(s[:10], "%Y-%m-%d")
                     .replace(tzinfo=timezone.utc).timestamp() * 1000)
    if not ms:
        return "", None
    dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    age = (datetime.now(timezone.utc) - dt).days
    return dt.strftime("%Y-%m-%d"), max(age, 0)


def normalize(values: list[float | None]) -> list[float | None]:
    """log1p + min-max。全相同或缺失时返回 None。"""
    logs = [math.log1p(v) if v is not None and v > 0 else None for v in values]
    vals = [v for v in logs if v is not None]
    if len(vals) < 2:
        return [None for _ in values]
    lo, hi = min(vals), max(vals)
    if hi - lo < 1e-9:
        return [0.5 if v is not None else None for v in logs]
    return [(v - lo) / (hi - lo) if v is not None else None for v in logs]


def build_records(items: list[dict]) -> list[dict]:
    """把原始卡片对象转换成一行业务记录（键为中文列名）。

    只做类型转换和字段映射，不做打分。评分在爱奇艺有两种字段名
    （recom_score / sns_score），哪个有值用哪个。
    列表排名按传入顺序生成，近似首页推荐流中的位置。
    """
    records = []
    for idx, it in enumerate(items, 1):
        pub, age = publish_date(it)
        # 爱奇艺的评分有时放在 recom_score，有时放在 sns_score
        rating = to_float(it.get("recom_score")) or to_float(it.get("sns_score"))
        records.append({
            "列表排名": idx,
            "视频ID": video_id(it),
            "标题": (it.get("title") or it.get("display_name") or "").strip(),
            "描述": (it.get("desc") or it.get("description") or "").strip()[:200],
            "详情页": (it.get("page_url") or "").split("?")[0],
            "封面": it.get("image_url") or it.get("image_url_normal") or "",
            "模块": it.get("_module", ""),
            "热度值": to_int(it.get("hot_score")),
            "热度等级": to_int(it.get("hot_score_level")),
            "播放量": to_int(it.get("playCnt")),
            "评分": rating,
            "社交评分": to_float(it.get("sns_score")),
            "点赞量": None,
            "收藏量": None,
            "评论量": None,
            "讨论数": None,
            "弹幕量": None,
            "发布时间": pub,
            "发布天数": age,
            "年份": it.get("year"),
            "标签": it.get("tag") or "",
            # 接口里的 duration 单位就是分钟
            "时长分钟": round(float(it["duration"]), 1) if isinstance(it.get("duration"), (int, float)) and it["duration"] else None,
            "会员": "是" if it.get("isVip") else "否",
            "详情页采集": "",
            "_raw": it,
        })
    return records


# --------------------------------------------------------------------------
# 详情页补采
# --------------------------------------------------------------------------
def apply_detail(r: dict, data: dict) -> None:
    """把详情页结果合并进记录。

    卡片层已有的值优先，详情页只补空缺，避免不同页面口径互相覆盖。
    """
    if data.get("hot"):
        r["热度值"] = data["hot"]
    if data.get("discuss"):
        r["讨论数"] = data["discuss"]
    if data.get("score") and not r.get("评分"):
        r["评分"] = data["score"]
    r["详情页采集"] = data.get("status") or "无数据"


def enrich_details(records: list[dict], cfg: dict, refresh: bool = False) -> None:
    """对缺少热度值的卡片打开详情页，补热度值和讨论数。

    结果按天缓存在 output/.detail_cache_YYYYMMDD.json，中断后重跑可续。
    """
    dcfg = cfg.get("detail", {})
    if not dcfg.get("enabled", True):
        for r in records:
            r["详情页采集"] = "未启用"
        return

    from playwright.sync_api import sync_playwright

    today = datetime.now().strftime("%Y%m%d")
    cache_path = ROOT / "output" / f".detail_cache_{today}.json"
    cache: dict = {}
    if cache_path.exists() and not refresh:
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    skip = set(dcfg.get("skip_modules", ["pca_recommend_short"]))
    targets = [r for r in records if not r["热度值"] and r["模块"] not in skip]
    targets = targets[: int(dcfg.get("max_items", 100))]
    target_ids = {id(r) for r in targets}
    for r in records:
        if id(r) not in target_ids and not r["详情页采集"]:
            r["详情页采集"] = "已有热度值" if r["热度值"] else "跳过"
    if not targets:
        print("没有需要补采详情页的条目")
        return

    print(f"补采详情页 {len(targets)} 条（缓存 {len(cache)} 条）...")
    timeout = int(dcfg.get("timeout_ms", 3500))
    delay_ms = int(dcfg.get("delay_ms", 400))

    with sync_playwright() as p:
        ctx, browser = open_context(p, cfg)

        ctx.route("**/*", block_heavy_resources)
        page = ctx.new_page()
        page.set_default_navigation_timeout(20000)

        for i, r in enumerate(targets, 1):
            vid = r["视频ID"]
            if vid in cache:
                apply_detail(r, cache[vid])
                continue

            status, hot, discuss, score = "无数据", None, None, None
            try:
                # 详情页是 React 渲染，必须等 DOMContentLoaded，commit 太早拿不到热度
                page.goto(r["详情页"], wait_until="domcontentloaded", timeout=20000)
                if "/v_" not in page.url:
                    # 微短剧/短视频没有 PC 详情页，会跳回爱奇艺首页
                    status = "页面不可用"
                else:
                    data = extract_detail_from_page(page, timeout)
                    hot, score, discuss = data["hot"], data["score"], data["discuss"]
                    if hot or discuss or score:
                        status = "成功"
            except Exception:
                status = "失败"

            cache[vid] = {"hot": hot, "discuss": discuss, "score": score,
                          "status": status, "date": today}
            apply_detail(r, cache[vid])
            try:
                cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass

            if i % 5 == 0 or i == len(targets):
                print(f"  详情页 {i}/{len(targets)}")
            time.sleep(delay_ms / 1000 + random.random() * 0.4)

        page.close()
        ctx.close()
        if browser:
            browser.close()


# --------------------------------------------------------------------------
# 热度指数
# --------------------------------------------------------------------------
def compute_heat(records: list[dict], cfg: dict) -> None:
    """计算热度指数及排名，结果直接写回每条记录。

    公式：
        base = Σ(w_i × norm_i) / Σ(w_i)    # 只在有值的指标上归一
        heat = 100 × base × 时间衰减 × 数据完整度

    - norm_i：计数类先 log1p 再在本批次内 min-max，避免播放量一家独大
    - 时间衰减：0.5^(发布天数 / 半衰期)，并设下限，老片不会直接归零
    - 数据完整度：实际参与计算的权重 / 总权重，防止只有排名的条目虚高
    """
    heat_cfg = cfg.get("heat", {})
    weights: dict[str, float] = heat_cfg.get("weights", {})
    half_life = float(heat_cfg.get("half_life_days", 14))
    floor = float(heat_cfg.get("recency_floor", 0.3))

    n = len(records)
    rank_norm = [1 - (r["列表排名"] - 1) / (n - 1) if n > 1 else 1.0 for r in records]
    norm = {
        "hot_score": normalize([r["热度值"] for r in records]),
        "play_cnt": normalize([r["播放量"] for r in records]),
        "rating": normalize([r["评分"] for r in records]),
        "rank": rank_norm,
    }

    for i, r in enumerate(records):
        total_w = sum(weights.get(k, 0) for k in norm)
        got_w = 0.0
        score = 0.0
        for k, w in weights.items():
            if k == "rank":
                v = norm["rank"][i]
            else:
                v = norm[k][i]
            if v is None:
                continue
            score += w * v
            got_w += w
        coverage = got_w / total_w if total_w else 0.0
        base = score / got_w if got_w else 0.0

        age = r["发布天数"]
        recency = 1.0 if age is None else max(floor, 0.5 ** (age / half_life))
        # 乘以数据完整度：只有排名一项信号的条目不应拿到接近满分
        r["热度指数"] = round(100 * base * recency * coverage, 2)
        r["数据完整度"] = round(coverage, 2)
        r["置信度"] = "高" if coverage >= 0.8 else ("中" if coverage >= 0.5 else "低")

    ranked = sorted(records, key=lambda x: x["热度指数"], reverse=True)
    for pos, r in enumerate(ranked, 1):
        r["热度排名"] = pos


# --------------------------------------------------------------------------
# 与上一次采集对比
# --------------------------------------------------------------------------
def load_previous_ranks(out_dir: Path, today: str) -> dict[str, int]:
    """读取上一次采集的 CSV，返回 {视频ID: 热度排名}。

    优先选今天之前最近的一份；没有则退回到最近一次运行。
    """
    candidates = []
    for f in out_dir.glob("iqiyi_首页_*.csv"):
        m = re.search(r"(\d{8})_(\d{6})", f.name)
        if not m:
            continue
        candidates.append((m.group(1), m.group(1) + m.group(2), f))
    if not candidates:
        return {}
    earlier = [c for c in candidates if c[0] < today]
    pick = max(earlier or candidates, key=lambda c: c[1])[2]
    ranks = {}
    try:
        with pick.open(encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                vid = row.get("视频ID")
                if vid and row.get("热度排名"):
                    ranks[vid] = int(row["热度排名"])
    except Exception:
        return {}
    return ranks


def apply_rank_change(records: list[dict], prev: dict[str, int]) -> None:
    """根据上一次采集的排名，写入 昨日排名 / 排名变化 / 变化 三列。

    排名变化 = 上次排名 - 本次排名，正数表示上升（名次数字变小）。
    上次没有的条目记为"新上榜"；完全没有历史数据时留空。
    """
    for r in records:
        old = prev.get(r["视频ID"])
        r["昨日排名"] = old if old else ""
        if old:
            delta = old - r["热度排名"]
            r["排名变化"] = delta
            r["变化"] = f"↑{delta}" if delta > 0 else (f"↓{-delta}" if delta < 0 else "—")
        else:
            r["排名变化"] = ""
            r["变化"] = "新上榜" if prev else ""


# --------------------------------------------------------------------------
# 输出
# --------------------------------------------------------------------------
CSV_COLUMNS = [
    "批次ID", "采集时间", "平台", "列表排名", "热度排名", "昨日排名", "排名变化", "变化",
    "视频ID", "标题", "描述", "模块", "热度值", "热度等级", "播放量",
    "点赞量", "收藏量", "评论量", "讨论数", "弹幕量",
    "评分", "社交评分", "发布时间", "发布天数", "年份", "标签", "时长分钟", "会员",
    "热度指数", "数据完整度", "置信度", "详情页采集", "详情页", "封面",
]


def write_outputs(records: list[dict], cfg: dict) -> tuple[Path, Path]:
    """写 CSV 和 JSONL，返回两个文件的路径。

    - CSV：utf-8-sig（带 BOM），Windows Excel 双击打开中文不乱码；列顺序固定，
      方便业务方做透视表
    - JSONL：一行一条，保留完整原始接口数据和来源 URL，用于回溯、重新解析
    """
    out_dir = ROOT / cfg.get("output_dir", "output")
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    batch = f"iqiyi-{stamp}"
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for r in records:
        r["批次ID"] = batch
        r["采集时间"] = now
        r["平台"] = cfg.get("platform", "iqiyi")

    csv_path = out_dir / f"iqiyi_首页_{stamp}.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in sorted(records, key=lambda x: x["列表排名"]):
            w.writerow(r)

    jsonl_path = out_dir / f"iqiyi_首页_{stamp}.jsonl"
    with jsonl_path.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps({
                "batch_id": batch, "crawl_time": now, "platform": cfg.get("platform"),
                "source_url": r["详情页"], "source_api": r["_raw"].get("_api"),
                "list_rank": r["列表排名"], "heat_index": r["热度指数"],
                "raw": r["_raw"],
            }, ensure_ascii=False) + "\n")

    return csv_path, jsonl_path


# --------------------------------------------------------------------------
def main() -> int:
    """命令行入口：采集 → 解析 → 补采 → 打分 → 对比 → 输出 → 推送。

    返回 0 表示正常结束，1 表示没有拿到任何卡片（通常意味着页面结构变化
    或被风控），方便任务计划程序判断成败。
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--dry-run", action="store_true", help="使用 probe/api 下已保存的响应，不联网")
    ap.add_argument("--no-detail", action="store_true", help="不补采详情页")
    ap.add_argument("--refresh-details", action="store_true", help="忽略当天的详情页缓存，重新补采")
    ap.add_argument("--no-db", action="store_true", help="本次不写 MySQL")
    args = ap.parse_args()

    cfg = json.loads((ROOT / args.config).read_text(encoding="utf-8"))

    if args.dry_run:
        responses = []
        for f in sorted((ROOT / "probe" / "api").glob("*.json")):
            responses.append({"url": f"file://{f.name}", "body": f.read_text(encoding="utf-8")})
    else:
        print(f"打开 {cfg['homepage_url']} ...")
        responses = collect_responses(cfg)

    items = unique_items(parsed_items(responses))
    target = int(cfg.get("target_count", 100))
    items = items[:target]
    print(f"解析到 {len(items)} 条视频卡片")

    if not items:
        print("没有解析到任何卡片，可能页面结构变了或被风控。", file=sys.stderr)
        return 1

    records = build_records(items)
    if not (args.no_detail or args.dry_run):
        enrich_details(records, cfg, refresh=args.refresh_details)
    elif args.dry_run:
        for r in records:
            r["详情页采集"] = "未启用"
    compute_heat(records, cfg)

    out_dir = ROOT / cfg.get("output_dir", "output")
    today = datetime.now().strftime("%Y%m%d")
    prev = load_previous_ranks(out_dir, today)
    apply_rank_change(records, prev)

    csv_path, jsonl_path = write_outputs(records, cfg)
    print(f"CSV : {csv_path}")
    print(f"原始: {jsonl_path}")

    db_cfg = cfg.get("database") or {}
    if db_cfg.get("enabled") and not args.no_db:
        try:
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from storage_mysql import import_csv
            written = import_csv(csv_path, cfg)
            print(f"MySQL: 已写入 {written} 条到 {db_cfg.get('database')}")
        except Exception as exc:
            # 数据库不可用不应该影响本地 CSV / 日报，这是运维上的降级设计
            print(f"MySQL 写入失败（不影响本次采集）: {exc}", file=sys.stderr)

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from notify import notify
    notify(records, cfg, out_dir, datetime.now().strftime("%Y-%m-%d"),
           int(cfg.get("notify", {}).get("top_n", 10)))

    top = sorted(records, key=lambda x: x["热度排名"])[:10]
    for r in top:
        print(f"  {r['热度排名']:>3}. {r['热度指数']:>6.2f}  {r['标题'][:30]}  {r.get('变化', '')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
