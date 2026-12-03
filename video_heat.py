"""单条视频热度抓取 —— 对应面试题"给定公开视频 URL，抓取热度值"。

用法：
    python video_heat.py https://www.iqiyi.com/v_xxxxxxxx.html
    python video_heat.py <url> --json       # 输出 JSON，便于接入其他程序
    python video_heat.py <url> --headed     # 显示浏览器窗口，适合现场演示

退出码：
    0  抓取完成（即使页面没有热度值，也会返回其余可用字段）
    2  页面无效（链接错误、跳转到首页、被风控）
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import iqiyi_home as core  # noqa: E402


def normalize_url(url: str) -> str:
    """补全协议；去掉分享链接里无用的查询参数。"""
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    elif not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url.split("?")[0]


def fetch_one(url: str, cfg: dict, timeout_ms: int = 5000) -> dict:
    """打开单个视频页，返回标题、URL、热度值、评分、讨论数。"""
    from playwright.sync_api import sync_playwright

    result = {
        "url": url,
        "title": "",
        "hot_score": None,
        "score": None,
        "discuss_count": None,
        "status": "ok",
        "crawled_at": datetime.now().isoformat(timespec="seconds"),
    }
    with sync_playwright() as p:
        ctx, browser = core.open_context(p, cfg)
        ctx.route("**/*", core.block_heavy_resources)
        page = ctx.new_page()
        page.set_default_navigation_timeout(30000)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            # 无效链接会跳回爱奇艺首页，URL 里不再有 /v_
            if "/v_" not in page.url:
                result["status"] = "invalid_page"
                return result
            result["title"] = (page.title() or "").split("-")[0].strip()
            data = core.extract_detail_from_page(page, timeout_ms)
            result.update({
                "hot_score": data["hot"],
                "score": data["score"],
                "discuss_count": data["discuss"],
            })
            if not any((data["hot"], data["score"], data["discuss"])):
                result["status"] = "no_metrics"
            return result
        except Exception as exc:  # 网络错误、超时、页面结构变化
            result["status"] = "error"
            result["error"] = str(exc)[:200]
            return result
        finally:
            page.close()
            ctx.close()
            if browser:
                browser.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="抓取单个爱奇艺视频页的热度值")
    ap.add_argument("url", help="爱奇艺视频页 URL，或包含 URL 的分享文本")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出")
    ap.add_argument("--headed", action="store_true", help="显示浏览器窗口")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--timeout", type=int, default=5000, help="等待热度元素的毫秒数")
    args = ap.parse_args()

    root = Path(__file__).resolve().parent
    cfg = json.loads((root / args.config).read_text(encoding="utf-8"))
    if args.headed:
        cfg["headless"] = False

    url = normalize_url(args.url)
    result = fetch_one(url, cfg, args.timeout)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"标题    : {result['title'] or '—'}")
        print(f"链接    : {result['url']}")
        print(f"热度值  : {result['hot_score'] if result['hot_score'] is not None else '—'}")
        print(f"评分    : {result['score'] if result['score'] is not None else '—'}")
        print(f"讨论数  : {result['discuss_count'] if result['discuss_count'] is not None else '—'}")
        print(f"状态    : {result['status']}")
        if result.get("error"):
            print(f"错误    : {result['error']}")

    return 2 if result["status"] in ("invalid_page", "error") else 0


if __name__ == "__main__":
    raise SystemExit(main())
