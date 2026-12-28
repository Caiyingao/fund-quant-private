"""Send each daily FundQuant report or failure alert via QQ Mail SMTP."""
import datetime as dt
from email.message import EmailMessage
from email.utils import formataddr
import json
import os
from pathlib import Path
import smtplib
import ssl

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

url = f"https://github.com/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
content = f"{record['body']}\n\n运行记录：{url}\n北京时间：{now:%H:%M:%S}"

smtp_user = os.environ.get("SMTP_USER", "").strip()
smtp_pass = os.environ.get("SMTP_PASS", "").strip().replace(" ", "")
smtp_to = os.environ.get("SMTP_TO", "").strip() or smtp_user
if not smtp_user or not smtp_pass:
    raise SystemExit("Missing SMTP_USER or SMTP_PASS secret")

msg = EmailMessage()
msg["Subject"] = subject
msg["From"] = formataddr(("五基提醒", smtp_user))
msg["To"] = smtp_to
msg.set_content(content, charset="utf-8")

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
