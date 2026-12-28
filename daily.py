"""Read only the reviewed FundQuant revision; write local samples and a private Issue draft."""
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path.cwd()
BACKEND = ROOT / "engine/backend"
sys.path.insert(0, str(BACKEND))
TZ = ZoneInfo("Asia/Shanghai")
DAY = os.environ["DAY"]
MODE = os.environ["MODE"]
HOME = Path.home() / "Library/Application Support/FundQuant"
SNAPS = ROOT / "snapshots"
DRAFT = ROOT / "issue.json"

def now():
    return datetime.now(TZ)

def wait(slot):
    target = datetime.fromisoformat(DAY + "T" + slot).replace(tzinfo=TZ)
    time.sleep(max(0, (target - now()).total_seconds()))

def write(body, expires=None):
    DRAFT.write_text(json.dumps(dict(body=body, expires=expires), ensure_ascii=False))

def audit():
    result = subprocess.run(["node", "backend/audit.mjs", "--live"], cwd=ROOT/"engine",
                            capture_output=True, timeout=65, text=True)
    if result.returncode:
        print("Audit failed:", result.stderr.splitlines()[:3])
        raise RuntimeError("无法核对行情或最新持仓")
    data = json.loads(result.stdout)
    if not data["bookSource"].startswith("GitHub main"):
        raise ValueError("持仓来源异常")
    print("Live audit:", data["session"], data["bookSource"], len(data["funds"]))
    return data

def capture():
    try:
        sampler.sample()
    except Exception as error:
        print("Sampling unavailable:", type(error).__name__, flush=True)

def evening():
    capture()
    samples = sorted(HOME.glob(DAY + "-14??.json"))
    if not samples:
        write("没有当天有效的五基快照，无法计算误差。")
        return
    import requests
    response = requests.get("https://caiyingao.github.io/fund-quant/report.json",
                            params={"t":int(time.time())}, timeout=14)
    response.raise_for_status()
    funds = {f["code"]: f for f in response.json()["funds"]}
    rows = ["估算涨跌幅减正式涨跌幅，单位为百分点。", "", "采样时间 | " + " | ".join(FUNDS), "---" * 1 + " | ---" * 5]
    for path in samples:
        pulse = json.loads(path.read_text())
        if pulse["day"] != DAY or [f["code"] for f in pulse["funds"]] != list(FUNDS):
            raise ValueError("样本不匹配")
        values = []
        for item in pulse["funds"]:
            fund = funds[item["code"]]
            values.append(f"{item['estMove']-fund['change']:+.3f}" if fund["latest"] == DAY else "待披露")
        rows.append(pulse["generated"][11:19] + " | " + " | ".join(values))
    write("\n".join(rows))

def run():
    global sampler, FUNDS
    import mac_sampler as sampler
    from intraday import FUNDS, opendate, quote_batch, BASKET
    from render import render
    HOME.mkdir(parents=True, exist_ok=True)
    SNAPS.mkdir(exist_ok=True)
    for file in BACKEND.glob("*.py"):
        shutil.copyfile(file, HOME/file.name)
    for file in SNAPS.glob(DAY+"-14??.json"):
        shutil.copyfile(file, HOME/file.name)
    if DAY > max(opendate) or DAY < min(opendate):
        raise ValueError("交易日历覆盖不足")
    if MODE == "probe":
        capture()
        ticks, _ = quote_batch(BASKET)
        data = audit()
        if not ticks or not (HOME/"base.json").exists() or [f["code"] for f in data["funds"]] != list(FUNDS):
            raise RuntimeError("行情或报告未就绪")
        safe, expiry = render(data, FUNDS, opendate, now())
        if expiry or data["tail"]:
            safe = "尾盘时段仅探测数据，不发送模拟操作。"
        write(f"云端联调完成。行情接口返回 {len(ticks)} 个标的，已核对五只基金和 GitHub main 持仓。当前时段为{data['session']}。仅验证数据链路，正式结果见当日提醒。\n\n时效检查：{safe}")
        return
    if DAY not in opendate:
        if MODE == "afternoon":
            write("今日休市，无需操作。")
        return
    if MODE == "evening":
        wait("22:45")
        evening()
        return
    history = HOME/"source-health.json"
    previous_health = SNAPS/"health.json"
    if previous_health.exists() and previous_health.stat().st_size > 2:
        shutil.copyfile(previous_health, history)
    for slot in ("14:35", "14:43", "14:45", "14:47", "14:49"):
        wait(slot)
        if now().strftime("%H:%M") == slot:
            capture()
            if history.exists():
                shutil.copyfile(history, previous_health)
            for file in HOME.glob(DAY+"-14??.json"):
                shutil.copyfile(file, SNAPS/file.name)
    wait("14:50")
    print("Frozen samples:", len(list(SNAPS.glob(DAY+"-14??.json"))), flush=True)
    if now().strftime("%H:%M") >= "15:00" or now().date().isoformat() != DAY:
        write("已错过截止时间，仅供复盘。")
        return
    for attempt in range(2):
        try:
            data = audit()
            if now().hour >= 15:
                write("已错过截止时间，仅供复盘。")
                return
            body, expires = render(data, FUNDS, opendate, now())
            write(body, expires)
            if expires or now().strftime("%H:%M") != "14:50":
                return
        except Exception as error:
            print("Reminder unavailable:", type(error).__name__)
            if attempt:
                raise
        time.sleep(3)

if __name__ == "__main__":
    run()
