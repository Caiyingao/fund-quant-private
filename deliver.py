"""Send each daily FundQuant report or failure alert via QQ Mail SMTP (HTML + text)."""
import datetime as dt
from email.message import EmailMessage
from email.utils import formataddr
import html
import json
import os
from pathlib import Path
import re
import smtplib
import ssl

BADGE_STYLES = {
    "加仓": ("#eff6ff", "#1d4ed8", "#bfdbfe"),
    "买入": ("#eff6ff", "#1d4ed8", "#bfdbfe"),
    "减仓": ("#f5f3ff", "#6d28d9", "#ddd6fe"),
    "卖出": ("#f5f3ff", "#6d28d9", "#ddd6fe"),
    "不动": ("#f1f5f9", "#475569", "#cbd5e1"),
    "暂停": ("#fff7ed", "#c2410c", "#fed7aa"),
}
FONT_STACK = (
    "-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',"
    "'Helvetica Neue',Arial,sans-serif"
)
MONO_STACK = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"
LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
FUND_HEAD_RE = re.compile(r"^(.+?)\s+(\d{6})\s*·\s*(.+)$")
METRICS_RE = re.compile(
    r"^阶段\s*([^，]+)，\s*市值\s*([^，]+)，\s*扣费收益率\s*([^，]+)，\s*回本距离\s*([^。]+)。?$"
)


def badge_colors(label):
    for key, colors in BADGE_STYLES.items():
        if key in label:
            return colors
    return ("#f1f5f9", "#475569", "#cbd5e1")


def signed_color(value):
    val = value.strip()
    if val.startswith("-"):
        return "#059669"
    if val.startswith("+"):
        return "#dc2626"
    return "#0f172a"


def inline_html(text):
    """Escape text and safely convert **bold** and [label](https://...) links."""
    parts = []
    pos = 0
    pattern = re.compile(r"(\[[^\]]+\]\(https?://[^\s)]+\)|\*\*[^*]+\*\*)")
    for match in pattern.finditer(text):
        if match.start() > pos:
            parts.append(html.escape(text[pos : match.start()], quote=True))
        token = match.group(0)
        link = LINK_RE.fullmatch(token)
        bold = BOLD_RE.fullmatch(token)
        if link:
            label = html.escape(link.group(1), quote=True)
            href = html.escape(link.group(2), quote=True)
            parts.append(
                f'<a href="{href}" style="color:#1d4ed8;text-decoration:none;'
                f'font-weight:600;">{label}</a>'
            )
        elif bold:
            parts.append(f"<strong>{html.escape(bold.group(1), quote=True)}</strong>")
        pos = match.end()
    if pos < len(text):
        parts.append(html.escape(text[pos:], quote=True))
    return "".join(parts)


def is_table_block(lines):
    return (
        len(lines) >= 2
        and "|" in lines[0]
        and re.fullmatch(r"[\s|:\-]+", lines[1]) is not None
    )


def render_table(lines):
    headers = [c.strip() for c in lines[0].split("|")]
    rows = [[c.strip() for c in line.split("|")] for line in lines[2:] if line.strip()]
    ths = "".join(
        f'<th align="{"left" if i == 0 else "right"}" style="padding:8px 10px;'
        f'font-size:12px;color:#475569;font-weight:600;background:#f1f5f9;'
        f'border-bottom:1px solid #cbd5e1;white-space:nowrap;">'
        f"{html.escape(h, quote=True)}</th>"
        for i, h in enumerate(headers)
    )
    trs = []
    for r_idx, row in enumerate(rows):
        bg = "#ffffff" if r_idx % 2 == 0 else "#f8fafc"
        tds = []
        for i, cell in enumerate(row):
            color = signed_color(cell) if i > 0 else "#334155"
            font = MONO_STACK
            tds.append(
                f'<td align="{"left" if i == 0 else "right"}" style="padding:8px 10px;'
                f"font-size:12px;color:{color};font-family:{font};"
                f'border-bottom:1px solid #e2e8f0;white-space:nowrap;">'
                f"{html.escape(cell, quote=True)}</td>"
            )
        trs.append(f'<tr style="background:{bg};">{"".join(tds)}</tr>')
    return (
        '<div style="overflow-x:auto;border:1px solid #e2e8f0;border-radius:10px;'
        'background:#ffffff;margin:12px 0;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        f'style="border-collapse:collapse;"><thead><tr>{ths}</tr></thead>'
        f'<tbody>{"".join(trs)}</tbody></table></div>'
    )


def render_metrics_strip(stage, amount, ret, breakeven):
    ret_color = signed_color(ret)
    items = [
        ("阶段", stage, "#0f172a"),
        ("市值", amount, "#0f172a"),
        ("扣费收益率", ret, ret_color),
        ("回本距离", breakeven, "#0f172a"),
    ]
    cells = []
    for idx, (label, val, color) in enumerate(items):
        border_left = "border-left:1px solid #e2e8f0;" if idx else ""
        cells.append(
            f'<td width="25%" valign="top" style="padding:9px 10px;{border_left}">'
            f'<div style="font-size:11px;color:#64748b;margin-bottom:3px;">'
            f"{html.escape(label, quote=True)}</div>"
            f'<div style="font-size:13px;font-weight:700;color:{color};'
            f'font-family:{MONO_STACK};line-height:1.3;">'
            f"{html.escape(val, quote=True)}</div></td>"
        )
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        'style="border-collapse:collapse;background:#f8fafc;border:1px solid #e2e8f0;'
        f'border-radius:8px;margin:10px 0 8px 0;"><tr>{"".join(cells)}</tr></table>'
    )


def render_fund_card(heading, blocks):
    match = FUND_HEAD_RE.fullmatch(heading)
    name, code, label = match.group(1), match.group(2), match.group(3)
    bg, fg, bd = badge_colors(label)
    parts = []
    if blocks:
        lead = blocks[0]
        parts.append(
            f'<div style="font-size:14px;font-weight:600;color:#0f172a;'
            f'line-height:1.65;margin-bottom:4px;">{inline_html(lead)}</div>'
        )
    detail_rows = []
    metrics_html = ""
    for b_idx, blk in enumerate(blocks[1:]):
        m = METRICS_RE.fullmatch(blk.strip())
        if m:
            metrics_html = render_metrics_strip(*m.groups())
            continue
        if b_idx == 0 and blk.startswith("还差 "):
            parts.append(
                f'<div style="font-size:12px;color:#64748b;line-height:1.6;'
                f'margin-bottom:2px;">{inline_html(blk)}</div>'
            )
            continue
        detail_rows.append(
            f'<div style="font-size:12px;color:#475569;line-height:1.65;'
            f'padding:3px 0;">{inline_html(blk)}</div>'
        )
    if metrics_html:
        parts.append(metrics_html)
    if detail_rows:
        parts.append(
            '<div style="margin-top:6px;padding-top:6px;border-top:1px dashed #e2e8f0;">'
            f'{"".join(detail_rows)}</div>'
        )
    return (
        '<div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;'
        'margin:12px 0;overflow:hidden;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        'style="border-collapse:collapse;background:#fafbfd;'
        'border-bottom:1px solid #e2e8f0;"><tr>'
        '<td style="padding:11px 16px;">'
        f'<span style="font-size:15px;font-weight:700;color:#0f172a;">'
        f"{html.escape(name, quote=True)}</span>"
        f'<span style="font-size:12px;color:#64748b;font-family:{MONO_STACK};'
        f'margin-left:8px;">{html.escape(code, quote=True)}</span></td>'
        '<td align="right" style="padding:11px 16px;white-space:nowrap;">'
        f'<span style="display:inline-block;padding:3px 10px;border-radius:999px;'
        f"font-size:12px;font-weight:700;background:{bg};color:{fg};"
        f'border:1px solid {bd};">{html.escape(label, quote=True)}</span>'
        '</td></tr></table>'
        f'<div style="padding:12px 16px 14px 16px;">{"".join(parts)}</div></div>'
    )


def render_generic_card(heading, blocks):
    items_html = []
    for blk in blocks:
        lines = [ln for ln in blk.splitlines() if ln.strip()]
        if lines and all(ln.lstrip().startswith("- ") for ln in lines):
            lis = "".join(
                f'<li style="margin:4px 0;font-size:12px;color:#475569;line-height:1.6;">'
                f'{inline_html(ln.lstrip()[2:])}</li>'
                for ln in lines
            )
            items_html.append(
                f'<ul style="margin:6px 0;padding-left:18px;">{lis}</ul>'
            )
        elif is_table_block(lines):
            items_html.append(render_table(lines))
        else:
            joined = "<br>".join(inline_html(ln) for ln in lines)
            items_html.append(
                f'<div style="font-size:12px;color:#475569;line-height:1.7;'
                f'margin:5px 0;">{joined}</div>'
            )
    return (
        '<div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;'
        'margin:12px 0;overflow:hidden;">'
        '<div style="padding:10px 16px;background:#f8fafc;'
        'border-bottom:1px solid #e2e8f0;font-size:13px;font-weight:700;'
        f'color:#1e293b;">{html.escape(heading, quote=True)}</div>'
        f'<div style="padding:10px 16px 12px 16px;">{"".join(items_html)}</div></div>'
    )


def render_footer_links(line):
    links = LINK_RE.findall(line)
    if not links:
        return ""
    buttons = []
    for idx, (label, href) in enumerate(links):
        safe_label = html.escape(label, quote=True)
        safe_href = html.escape(href, quote=True)
        if idx == 0:
            style = (
                "display:inline-block;padding:8px 16px;border-radius:8px;"
                "background:#132033;color:#ffffff;font-size:13px;font-weight:600;"
                "text-decoration:none;margin-right:8px;"
            )
        else:
            style = (
                "display:inline-block;padding:8px 16px;border-radius:8px;"
                "background:#ffffff;color:#1e293b;font-size:13px;font-weight:600;"
                "text-decoration:none;border:1px solid #cbd5e1;margin-right:8px;"
            )
        buttons.append(f'<a href="{safe_href}" style="{style}">{safe_label}</a>')
    return f'<div style="margin:16px 0 6px 0;">{"".join(buttons)}</div>'


def render_email_html(body, section, day, now_str, run_url):
    raw_blocks = [b.strip() for b in re.split(r"\n\s*\n", body.strip()) if b.strip()]
    intro_blocks = []
    sections = []
    footer_buttons = ""
    current_head = None
    current_blocks = []

    for blk in raw_blocks:
        if blk.startswith("### "):
            if current_head is not None:
                sections.append((current_head, current_blocks))
            current_head = blk[4:].strip()
            current_blocks = []
            continue
        if current_head is not None and re.fullmatch(
            r"\[[^\]]+\]\(https?://[^\s)]+\)(?:\s*·\s*\[[^\]]+\]\(https?://[^\s)]+\))*",
            blk,
        ):
            footer_buttons = render_footer_links(blk)
            continue
        if current_head is None:
            intro_blocks.append(blk)
        else:
            current_blocks.append(blk)
    if current_head is not None:
        sections.append((current_head, current_blocks))

    verdict_html = ""
    meta_lines = []
    for idx, blk in enumerate(intro_blocks):
        lines = [ln for ln in blk.splitlines() if ln.strip()]
        if is_table_block(lines):
            meta_lines.append(render_table(lines))
            continue
        bold_match = BOLD_RE.fullmatch(blk) if idx == 0 else None
        if bold_match or (idx == 0 and len(intro_blocks) == 1):
            text = bold_match.group(1) if bold_match else blk
            if any(k in text for k in ("失败", "失效", "错过", "暂停")):
                v_bg, v_fg, v_bd = "#fef2f2", "#b91c1c", "#fecaca"
            elif any(k in text for k in ("加仓", "买入")):
                v_bg, v_fg, v_bd = "#eff6ff", "#1d4ed8", "#bfdbfe"
            elif any(k in text for k in ("减仓", "卖出")):
                v_bg, v_fg, v_bd = "#f5f3ff", "#6d28d9", "#ddd6fe"
            else:
                v_bg, v_fg, v_bd = "#f8fafc", "#0f172a", "#cbd5e1"
            verdict_html = (
                f'<div style="background:{v_bg};border:1px solid {v_bd};'
                f'border-radius:10px;padding:12px 15px;font-size:15px;'
                f'font-weight:700;color:{v_fg};line-height:1.5;margin-bottom:10px;">'
                f"{html.escape(text, quote=True)}</div>"
            )
            continue
        meta_lines.append(
            f'<div style="font-size:12px;color:#475569;line-height:1.7;'
            f'margin:4px 0;">{"<br>".join(inline_html(ln) for ln in lines)}</div>'
        )

    cards_html = []
    for head, blocks in sections:
        if FUND_HEAD_RE.fullmatch(head):
            cards_html.append(render_fund_card(head, blocks))
        else:
            cards_html.append(render_generic_card(head, blocks))

    safe_section = html.escape(section, quote=True)
    safe_day = html.escape(day, quote=True)
    safe_now = html.escape(now_str, quote=True)
    safe_url = html.escape(run_url, quote=True)

    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"></head>'
        f'<body style="margin:0;padding:0;background:#f3f5f9;font-family:{FONT_STACK};'
        'color:#1e293b;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        'style="border-collapse:collapse;background:#f3f5f9;"><tr><td align="center" '
        'style="padding:20px 12px;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
        'style="border-collapse:collapse;max-width:640px;">'
        # Header banner
        '<tr><td style="background:#132033;border-radius:14px 14px 0 0;'
        'padding:18px 22px;">'
        '<div style="display:inline-block;padding:2px 9px;border-radius:999px;'
        'background:#233349;color:#e2e8f0;font-size:11px;'
        f'font-weight:600;margin-bottom:8px;">五基提醒 · {safe_section}</div>'
        f'<div style="font-size:20px;font-weight:700;color:#ffffff;letter-spacing:0.2px;">'
        f"{safe_day}</div>"
        f'<div style="font-size:12px;color:#94a3b8;margin-top:3px;">北京时间 {safe_now}</div>'
        "</td></tr>"
        # Body wrapper
        '<tr><td style="background:#f8fafc;border-left:1px solid #e2e8f0;'
        'border-right:1px solid #e2e8f0;border-bottom:1px solid #e2e8f0;'
        'border-radius:0 0 14px 14px;padding:18px 18px 16px 18px;">'
        f'{verdict_html}'
        + (
            '<div style="background:#ffffff;border:1px solid #e2e8f0;'
            f'border-radius:10px;padding:10px 14px;margin-bottom:12px;">'
            f'{"".join(meta_lines)}</div>'
            if meta_lines
            else ""
        )
        + f'{"".join(cards_html)}'
        + f'{footer_buttons}'
        + '<div style="margin-top:16px;padding-top:12px;border-top:1px solid #e2e8f0;'
        'font-size:11px;color:#94a3b8;line-height:1.6;">'
        f'北京时间 {safe_now} · '
        f'<a href="{safe_url}" style="color:#64748b;text-decoration:underline;">'
        '查看 GitHub Actions 运行记录</a>'
        "</div></td></tr></table></td></tr></table></body></html>"
    )


def main():
    day = os.environ["DAY"]
    mode = os.environ["MODE"]
    repo = os.environ["GITHUB_REPOSITORY"]
    section = {"probe": "云端联调", "afternoon": "14:50 操作提醒", "evening": "22:45 净值核对"}[mode]
    subject = f"五基提醒 · {day} · {section}"

    draft = Path("issue.json")
    record = (
        json.loads(draft.read_text())
        if draft.exists()
        else {"body": "云端采集或核验失败，暂停操作。请查看本次运行记录。"}
    )
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
    if mode == "afternoon" and record.get("expires"):
        if now.isoformat()[:10] != day or now.hour >= 15:
            record["body"] = "已错过截止时间，仅供复盘。"
        elif now.timestamp() >= record["expires"]:
            record["body"] = "发送时行情已失效，暂停操作。"

    body = record["body"].replace("暂无 个百分点", "暂无")
    url = f"https://github.com/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    now_str = f"{now:%H:%M:%S}"
    plain_content = f"{body}\n\n运行记录：{url}\n北京时间：{now_str}"
    html_content = render_email_html(body, section, day, now_str, url)

    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "").strip().replace(" ", "")
    smtp_to = os.environ.get("SMTP_TO", "").strip() or smtp_user
    if not smtp_user or not smtp_pass:
        raise SystemExit("Missing SMTP_USER or SMTP_PASS secret")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("五基提醒", smtp_user))
    msg["To"] = smtp_to
    msg.set_content(plain_content, charset="utf-8")
    msg.add_alternative(html_content, subtype="html", charset="utf-8")

    try:
        with smtplib.SMTP_SSL(
            "smtp.qq.com", 465, timeout=20, context=ssl.create_default_context()
        ) as server:
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
    except smtplib.SMTPResponseException as exc:
        raise SystemExit(f"SMTP error: {type(exc).__name__} code={exc.smtp_code}")
    except Exception as exc:
        raise SystemExit(f"SMTP error: {type(exc).__name__}")

    print(f"Email sent: {subject}")
    if not draft.exists():
        raise SystemExit("No report generated")


if __name__ == "__main__":
    main()
