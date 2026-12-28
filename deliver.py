"""Use the same Issue for every run on a Beijing date, including retries."""
import datetime as dt
import json
import os
import subprocess
from pathlib import Path

repo = os.environ["GITHUB_REPOSITORY"]
day = os.environ["DAY"]
mode = os.environ["MODE"]
title = f"五基提醒 · {day}"
marker = "<!-- fund-daily:" + day + " -->"
section = {"probe":"云端联调", "afternoon":"14:50 操作提醒", "evening":"22:45 净值核对"}[mode]

def api(path, payload=None):
    args = ["gh", "api", f"repos/{repo}/issues" + path]
    if payload:
        args += ["--method", "PATCH" if path else "POST", "--input", "-"]
    return json.loads(subprocess.check_output(args, input=json.dumps(payload) if payload else None,
                                             text=True, timeout=25))

existing = None
for page in range(1, 5):
    items = api(f"?state=all&sort=created&direction=desc&per_page=50&page={page}")
    existing = next((item for item in items if (item["body"] or "").startswith(marker)
                     and item["user"]["login"] == "github-actions[bot]" and "pull_request" not in item), None)
    if existing or len(items) < 50:
        break
draft = Path("issue.json")
record = json.loads(draft.read_text()) if draft.exists() else {"body":"云端采集或核验失败，暂停操作。请查看本次运行记录。"}
now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
if mode == "afternoon" and record.get("expires"):
    if now.isoformat()[:10] != day or now.hour >= 15:
        record["body"] = "已错过截止时间，仅供复盘。"
    elif now.timestamp() >= record["expires"]:
        record["body"] = "发送时行情已失效，暂停操作。"
url = f"https://github.com/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
part = f"## {section}\n\n{record['body']}\n\n[运行记录]({url}) · 北京时间 {now:%H:%M:%S}"
body = existing["body"] if existing else marker
start = "<!-- " + mode + " -->"
end = "<!-- /" + mode + " -->"
block = start + "\n" + part + "\n" + end
if start in body and end in body:
    body = body.split(start)[0] + block + body.split(end, 1)[1]
else:
    body += "\n\n" + block
result = api("/"+str(existing["number"]) if existing else "", {"body":body,"title":title})
if result["body"] != body:
    raise RuntimeError("Issue content mismatch")
print(result["html_url"])
if not draft.exists():
    raise SystemExit("No report generated")
