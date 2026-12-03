"""生成每日 Top N 日报，推送到企业微信机器人或邮箱。"""
from __future__ import annotations

import html
import json
import os
import smtplib
import ssl
import urllib.request
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path


def build_report(records: list[dict], top_n: int = 10, date_str: str = "") -> str:
    """生成纯文本 / Markdown 日报，用于企业微信和服务端留档。"""
    ranked = sorted(records, key=lambda r: int(r["热度排名"]))[:top_n]
    lines = [f"## 爱奇艺首页热度 Top{top_n} · {date_str}", ""]
    for r in ranked:
        change = r.get("变化") or ""
        title = str(r["标题"])[:40]
        lines.append(f"{r['热度排名']}. **{title}**　{r['热度指数']:.1f}　{change}")
    lines += [
        "",
        f"> 样本：首页前 {len(records)} 条卡片；指数为本批次相对值，仅用于当日排序。",
        "> 数据含热度值、播放量、评分、发布时间等公开指标。",
    ]
    return "\n".join(lines)


def build_html_report(records: list[dict], top_n: int = 10, date_str: str = "") -> str:
    """生成 HTML 日报：邮件正文用，表格带涨跌颜色，兼容常见邮件客户端。

    邮件客户端对 <style> 支持不稳定，所以全部用内联样式。
    """
    ranked = sorted(records, key=lambda r: int(r["热度排名"]))[:top_n]
    colors = {"↑": "#12a150", "↓": "#d93025"}
    rows = []
    for r in ranked:
        change = str(r.get("变化") or "")
        color = colors.get(change[:1], "#666")
        cells = [
            str(r["热度排名"]),
            html.escape(str(r["标题"])),
            f"{r['热度指数']:.1f}",
            f'<span style="color:{color}">{html.escape(change)}</span>',
            str(r["热度值"] or "—"),
            str(r["评分"] or "—"),
            str(r["讨论数"] or "—"),
        ]
        tds = "".join(
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee;'
            f'{"text-align:left" if i == 1 else "text-align:center"}">{c}</td>'
            for i, c in enumerate(cells)
        )
        rows.append(f"<tr>{tds}</tr>")

    return f"""<!doctype html>
<html><body style="margin:0;padding:20px;background:#f7f8fa;font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif">
<div style="max-width:720px;margin:0 auto;background:#fff;border-radius:10px;padding:24px">
<h2 style="margin:0 0 4px;font-size:20px;color:#222">爱奇艺首页热度 Top{top_n}</h2>
<p style="margin:0 0 16px;color:#888;font-size:13px">{date_str}</p>
<table style="width:100%;border-collapse:collapse;font-size:14px;color:#333">
<thead><tr style="background:#f2f3f5;color:#555">
<th style="padding:8px 10px;text-align:center">排名</th>
<th style="padding:8px 10px;text-align:left">视频</th>
<th style="padding:8px 10px;text-align:center">热度指数</th>
<th style="padding:8px 10px;text-align:center">变化</th>
<th style="padding:8px 10px;text-align:center">热度值</th>
<th style="padding:8px 10px;text-align:center">评分</th>
<th style="padding:8px 10px;text-align:center">讨论</th>
</tr></thead>
<tbody>{''.join(rows)}</tbody>
</table>
<p style="margin:18px 0 0;color:#999;font-size:12px;line-height:1.6">
样本：首页前 {len(records)} 条卡片；指数为本批次相对值，仅用于当日排序。<br>
数据含热度值、播放量、评分、发布时间等公开指标。
</p>
</div></body></html>"""


def send_wecom(webhook: str, content: str, timeout: int = 10) -> str:
    """POST 到企业微信群机器人，返回接口原始响应（errcode=0 表示成功）。"""
    payload = {"msgtype": "markdown", "markdown": {"content": content[:4000]}}
    req = urllib.request.Request(
        webhook,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def send_email(ecfg: dict, subject: str, text: str, html_body: str) -> None:
    """通过 SMTP 发送 HTML 邮件。

    认证用邮箱的 SMTP 授权码，不是登录密码；授权码优先从环境变量
    IQIYI_SMTP_PASSWORD 读取，避免明文写进仓库。
    """
    ecfg = ecfg or {}
    host = ecfg.get("host", "smtp.qq.com")
    port = int(ecfg.get("port", 465))
    use_ssl = bool(ecfg.get("use_ssl", True))
    username = (ecfg.get("username") or "").strip()
    # 优先读环境变量，避免把授权码写进配置文件
    password = os.environ.get("IQIYI_SMTP_PASSWORD") or ecfg.get("password") or ""
    to_addrs = ecfg.get("to_addrs") or []
    if isinstance(to_addrs, str):
        to_addrs = [to_addrs]

    if not username or not password:
        raise RuntimeError("发件邮箱或 SMTP 授权码未配置")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((ecfg.get("from_name", "爱奇艺热度日报"), username))
    msg["To"] = ", ".join(to_addrs)
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")

    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=25,
                              context=ssl.create_default_context()) as smtp:
            smtp.login(username, password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=25) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(username, password)
            smtp.send_message(msg)


def notify(records: list[dict], cfg: dict, out_dir: Path, date_str: str,
           top_n: int = 10) -> str:
    """写日报文件，并推送到已配置的渠道。返回 sent / no_channel / failed。"""
    text = build_report(records, top_n=top_n, date_str=date_str)
    html_body = build_html_report(records, top_n=top_n, date_str=date_str)
    md_path = out_dir / f"日报_{date_str.replace('-', '')}.md"
    try:
        md_path.write_text(text, encoding="utf-8")
        (out_dir / f"日报_{date_str.replace('-', '')}.html").write_text(
            html_body, encoding="utf-8")
    except Exception as exc:
        print(f"日报写入失败: {exc}")

    ncfg = cfg.get("notify") or {}
    results = []

    webhook = str(ncfg.get("wecom_webhook", "")).strip()
    if webhook:
        try:
            resp = send_wecom(webhook, text)
            print(f"企业微信推送结果: {resp[:200]}")
            results.append("wecom")
        except Exception as exc:
            print(f"企业微信推送失败: {exc}")

    ecfg = ncfg.get("email") or {}
    if ecfg.get("enabled"):
        subject = f"{ecfg.get('subject_prefix', '爱奇艺首页热度日报')} · {date_str}"
        try:
            send_email(ecfg, subject, text, html_body)
            print(f"邮件已发送: {', '.join(ecfg.get('to_addrs') or [])}")
            results.append("email")
        except Exception as exc:
            print(f"邮件发送失败: {exc}")

    if not results:
        print(f"未配置可用的推送渠道，日报已写入 {md_path}")
        return "no_channel"
    return "sent"


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    root = Path(__file__).resolve().parent
    cfg = json.loads((root / "config.json").read_text(encoding="utf-8"))
    if "--test" not in sys.argv:
        print("用法: python notify.py --test   # 按当前配置发送一封测试邮件")
        raise SystemExit(0)
    date_str = "测试"
    records = [{
        "热度排名": i, "标题": f"测试视频 {i}", "热度指数": 100 - i,
        "变化": "↑1" if i % 2 else "↓1", "热度值": 3000 + i,
        "评分": 9.0, "讨论数": 10000 * i,
    } for i in range(1, 11)]
    test_dir = root / "output" / "_notify_test"
    test_dir.mkdir(parents=True, exist_ok=True)
    print(notify(records, cfg, test_dir, date_str, 10))
