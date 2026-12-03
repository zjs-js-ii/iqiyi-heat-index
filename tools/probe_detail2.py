"""探测详情页接口：找热度值、讨论数、点赞/收藏等字段。"""
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
from playwright.sync_api import sync_playwright

OUT = Path("probe/detail2")
OUT.mkdir(parents=True, exist_ok=True)
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TARGETS = [
    ("drama", "https://www.iqiyi.com/v_1ewmjgivkm4.html"),
    ("short", "https://www.iqiyi.com/v_232fg6it8xk.html"),
]
KEYS = ("hot_score", "hotScore", "discuss", "comment", "like", "collect",
        "favorite", "playCount", "play_cnt", "danmaku", "score", "heat")

for tag, url in TARGETS:
    captured = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(user_agent=UA, viewport={"width": 1440, "height": 900})
        # 拦掉视频流，省流量也更快
        ctx.route(re.compile(r"\.(ts|mp4|m3u8|flv|m4s)(\?|$)"), lambda r: r.abort())
        page = ctx.new_page()

        def on_response(resp):
            try:
                if "json" not in resp.headers.get("content-type", ""):
                    return
                body = resp.text()
                if len(body) > 5_000_000:
                    return
                captured.append({"url": resp.url, "body": body})
            except Exception:
                pass

        page.on("response", on_response)
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(7000)

        text = page.inner_text("body")[:4000]
        (OUT / f"{tag}_text.txt").write_text(text, encoding="utf-8")

        hits = []
        for i, cap in enumerate(captured):
            low = cap["body"]
            if any(k.lower() in low.lower() for k in KEYS):
                hits.append(cap)
        (OUT / f"{tag}_api_index.txt").write_text(
            "\n".join(f"{i}: {c['url']} ({len(c['body'])})" for i, c in enumerate(hits)),
            encoding="utf-8",
        )
        for i, cap in enumerate(hits[:15]):
            (OUT / f"{tag}_{i:02d}.json").write_text(cap["body"], encoding="utf-8")
        print(tag, "text", len(text), "json", len(captured), "hits", len(hits))
        browser.close()
