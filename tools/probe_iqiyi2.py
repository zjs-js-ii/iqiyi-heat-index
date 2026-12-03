"""探测 v2：提取卡片文本、卡片 HTML 结构、以及接口 JSON 响应。"""
import json
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent.parent / "probe"
(OUT / "api").mkdir(parents=True, exist_ok=True)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def main() -> None:
    apis = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(user_agent=UA, viewport={"width": 1440, "height": 900})
        page = ctx.new_page()

        def on_response(resp):
            try:
                ctype = resp.headers.get("content-type", "")
                if "json" not in ctype:
                    return
                url = resp.url
                if "iqiyi" not in url:
                    return
                body = resp.text()
                apis.append({"url": url, "status": resp.status, "len": len(body), "body": body})
            except Exception as exc:  # noqa: BLE001
                apis.append({"url": resp.url, "status": resp.status, "error": str(exc)})

        page.on("response", on_response)
        page.goto("https://www.iqiyi.com/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        for _ in range(6):
            page.mouse.wheel(0, 1500)
            page.wait_for_timeout(1800)

        # 每张卡片：取 a 的最近祖先中带 card/Item 的容器
        cards = page.evaluate(
            """() => {
                const seen = new Map();
                document.querySelectorAll("a[href*='/v_']").forEach(a => {
                    let el = a;
                    for (let i = 0; i < 8 && el.parentElement; i++) {
                        el = el.parentElement;
                        const c = el.className || '';
                        if (typeof c === 'string' && /card|Card|Item|item/.test(c)) break;
                    }
                    const vid = a.href.match(/\\/v_[a-z0-9]+/);
                    if (!vid) return;
                    const key = vid[0];
                    if (!seen.has(key)) {
                        seen.set(key, {
                            vid: key,
                            href: a.href,
                            text: (el.innerText || '').trim(),
                            cls: String(el.className || ''),
                            html: el.outerHTML.slice(0, 4000)
                        });
                    }
                });
                return [...seen.values()];
            }"""
        )

        page.screenshot(path=str(OUT / "home.png"), full_page=False)

        lines = []
        lines.append(f"url={page.url}")
        lines.append(f"cards={len(cards)} apis={len(apis)}")
        lines.append("")
        for i, c in enumerate(cards[:40], 1):
            lines.append(f"[{i}] {c['vid']}  cls={c['cls'][:100]}")
            lines.append("TEXT: " + c["text"].replace("\n", " | ")[:500])
            lines.append("")
        (OUT / "report.txt").write_text("\n".join(lines), encoding="utf-8")

        # 卡片结构样本
        for i, c in enumerate(cards[:5], 1):
            (OUT / f"card_{i}.html").write_text(c["html"], encoding="utf-8")

        # 接口：只保留可能含内容的，且控制大小
        kept = []
        for a in apis:
            if "body" not in a:
                continue
            if len(a["body"]) > 3_000_000:
                continue
            if not re.search(r"(video|feed|card|recommend|home|play)", a["url"], re.I):
                continue
            kept.append(a)
        for i, a in enumerate(kept[:60]):
            (OUT / "api" / f"{i:02d}.json").write_text(a["body"], encoding="utf-8")
        index = [{"i": i, "url": a["url"], "len": a["len"]} for i, a in enumerate(kept[:60])]
        (OUT / "api_index.json").write_text(
            json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"cards={len(cards)} apis={len(apis)} kept={len(index)}")
        browser.close()


if __name__ == "__main__":
    main()
