"""探测视频详情页：看点赞 / 收藏 / 评论 / 热度等字段是否存在。"""
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
from playwright.sync_api import sync_playwright

OUT = Path("probe")
OUT.mkdir(exist_ok=True)
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TARGETS = [
    ("drama", "https://www.iqiyi.com/v_1ewmjgivkm4.html"),
    ("variety", "https://www.iqiyi.com/v_232fg6it8xk.html"),
]
KEYS = ("like", "fav", "collect", "comment", "danmaku", "play", "hot", "score", "share")

for tag, url in TARGETS:
    apis = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(user_agent=UA, viewport={"width": 1440, "height": 900})
        page = ctx.new_page()

        def on_response(resp):
            try:
                if "json" not in resp.headers.get("content-type", ""):
                    return
                if "iqiyi" not in resp.url:
                    return
                body = resp.text()
                if len(body) < 3_000_000:
                    apis.append({"url": resp.url, "body": body})
            except Exception:
                pass

        page.on("response", on_response)
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(6000)

        text = page.inner_text("body")[:6000]
        (OUT / f"detail_{tag}.txt").write_text(text, encoding="utf-8")

        hits = []
        for a in apis:
            low = a["body"].lower()
            if any(f'"{k}' in low for k in KEYS):
                hits.append(a["url"])
        (OUT / f"detail_{tag}_apis.txt").write_text("\n".join(hits), encoding="utf-8")
        print(tag, "text_len", len(text), "api_hits", len(hits))
        browser.close()
