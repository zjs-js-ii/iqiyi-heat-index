"""一次性探测脚本：打开爱奇艺首页，看看卡片层到底能拿到哪些字段。"""
import json
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent.parent / "probe"
OUT.mkdir(exist_ok=True)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def main() -> None:
    api_hits = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(user_agent=UA, viewport={"width": 1440, "height": 900})
        page = ctx.new_page()

        def on_response(resp):
            ctype = resp.headers.get("content-type", "")
            if "json" in ctype and "iqiyi" in resp.url:
                api_hits.append({"url": resp.url, "status": resp.status})

        page.on("response", on_response)
        page.goto("https://www.iqiyi.com/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)

        for _ in range(3):
            page.mouse.wheel(0, 1200)
            page.wait_for_timeout(1500)

        html = page.content()
        (OUT / "iqiyi_home.html").write_text(html, encoding="utf-8")

        # 视频链接形态：/v_xxxxxxxxx.html
        links = page.eval_on_selector_all(
            "a[href*='/v_']",
            """els => els.map((e, i) => {
                const card = e.closest('li,div[class*=card],div[class*=item],div[class*=module]');
                return {
                    rank: i,
                    href: e.href,
                    anchor_text: (e.innerText || '').trim().slice(0, 200),
                    card_text: card ? (card.innerText || '').trim().slice(0, 300) : '',
                    cls: e.className,
                    card_cls: card ? card.className : '',
                    img_alt: e.querySelector('img') ? (e.querySelector('img').alt || '') : ''
                };
            })""",
        )

        summary = {
            "final_url": page.url,
            "title": page.title(),
            "html_len": len(html),
            "video_link_count": len(links),
            "api_json_count": len(api_hits),
            "sample_links": links[:25],
            "sample_apis": api_hits[:40],
        }
        (OUT / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps({k: summary[k] for k in
                          ("final_url", "title", "html_len", "video_link_count", "api_json_count")},
                         ensure_ascii=False, indent=2))
        for item in links[:12]:
            print("-", item["href"][:80], "|", item["anchor_text"][:60].replace("\n", " / "))
        browser.close()


if __name__ == "__main__":
    main()
