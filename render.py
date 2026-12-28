"""Format the existing engine's verdicts without deriving trades from research."""
from datetime import datetime
from math import isfinite

def num(value, suffix=""):
    if isinstance(value, (float,int)) and isfinite(value):
        return f"{value:,.3f}".rstrip("0").rstrip(".")+suffix
    return "暂无"

def valid(row, day, previous, generated, now):
    if row["forDay"] != day or row["latest"] != previous:
        return False
    if not row.get("asOf") or not row.get("expires"):
        return False
    quote = datetime.fromisoformat(row["asOf"])
    expiry = datetime.fromisoformat(row["expires"])
    return (day+"T14:45" <= row["asOf"] and quote <= generated <= now < expiry
            and (generated-quote).total_seconds() <= 180 and (expiry-quote).total_seconds() <= 600
            and row["quality"] in ("中","较高") and row["move"] is not None and (row["band"] or 0)>0)

def render(data, names, calendar, now):
    day = now.date().isoformat()
    previous = calendar[calendar.index(day)-1]
    rows = data["funds"]
    if [r["code"] for r in rows] != list(names) or data["strategyVersion"] != "trade-v1.0":
        raise ValueError("基金或策略版本不匹配")
    if not data["tail"] or data["session"] != "尾盘" or not data["generated"].startswith(day+"T14:"):
        return "暂停操作。未取得今日有效尾盘快照。", None
    generated = datetime.fromisoformat(data["generated"])
    if generated > now or generated.minute < 45:
        return "暂停操作。快照生成时间异常。", None
    eligible = [r for r in rows if valid(r,day,previous,generated,now)]
    if any(r not in eligible and r["verdict"] in ("buy","sell") for r in rows):
        return "暂停操作。操作信号与时效核验不一致。", None
    buys = sorted([r for r in eligible if r["verdict"]=="buy"], key=lambda r:r["priority"] or 99)
    total = round(sum(r["buy"] for r in buys),2)
    if total > data["cash"] or any(r["buy"]<=0 for r in buys):
        return "暂停操作。现金预算校验失败。", None
    sells = [r for r in eligible if r["verdict"]=="sell"]
    if any(not 0 < r["sellShares"] <= sum(r["lots"][:2])+0.000001 for r in sells):
        return "暂停操作。可赎回份额核验失败。", None
    actions = [r["code"]+" "+r["label"] for r in buys+sells]
    deadline = min((r["expires"] for r in eligible), default=None)
    summary = "；".join(actions) if actions else "暂无可执行操作，详见逐基原因。"
    source = data["source"].replace("Mac","私有云").replace("本机","私有云")
    lines = [f"**{summary}**", f"拟加仓合计 {total:.2f} 元，现金池 {data['cash']:.2f} 元。请先核对支付宝交易状态、费用及实际截止时间。",
             f"北京时间 {data['beijing']} · {source} · {data['bookSource']} · 最早失效 {deadline or '无有效报价'}",
             "仅在报价有效且早于平台截止时间和 15:00 时参考。私有云补算独立于网页首次冻结记录。"]
    for r in rows:
        code = r["code"]
        live = r in eligible
        label = r["label"] if live and r["verdict"]!="pending" else "暂停"
        lines.extend(["", f"### {names[code]} {code} · {label}",r["reason"] or r["hint"]])
        if r["hint"] != r["reason"] and live:
            lines.append(r["hint"])
        if live:
            lines.append(f"模型 {num(r['move'],'%')} ±{num(r['band'])} 个百分点，k={num(r['k'])}，{r['asOf'][11:19]}，质量{r['quality']}。")
            valuation = r.get("valuation")
            if code in ("024481","016874") and valuation and valuation["asOf"]>=day+"T14:45" and datetime.fromisoformat(valuation["expires"])>now:
                lines.append(f"页面估值 {num(valuation['move'],'%')}（{valuation['asOf'][11:19]}），仅展示。")
        else:
            lines.append("尾盘报价、质量或净值日期未通过核验。")
        lines.append(f"阶段 {r['state']}，市值 {num(r['amount'])} 元，扣费收益率 {num(r['netReturnPct'],'%')}，回本距离 {num(r['breakevenPct'],'%')}。")
        if r["verdict"]=="sell" and live:
            lines.append("免赎、0.5%、1.5% 份额依次为 " + " / ".join(map(num,r["lots"]))+"。未满七天不卖。")
        zone = r.get("zone")
        if zone and zone["date"] == r["latest"]:
            condition = zone["next"]
            if zone.get("ma") and r["netReturnPct"] is not None and r["netReturnPct"]<0:
                condition += f"，均线参考 {zone['ma']['value']}（{zone['ma']['change']}%），仍需天数、斜率和预算确认"
            lines.append(f"{zone['date']} 净值参考：{condition}。")
        e = r.get("evidence") or {}
        lines.append(f"相似段 {e.get('count',0)}，10 日中位 {num(e.get('median'),'%')}，{e.get('level','未积累')}。尾盘平均绝对误差 {num(r.get('tailMAE'))} 个百分点，样本 {r['samples']}。")
    lines.extend(["","### 组合观察"])
    obs = data.get("observation") or {}
    if obs:
        lines.append(f"{obs['day']} · {obs['regime']}，守住 20 日线 {obs['breadth']} 只，20/60 日相关 {num(obs['corr20'])}/{num(obs['corr60'])}，60 日年化波动 {num(obs['volatility'],'%')}，同跌 {obs['downDays']} 天。")
        c = obs.get("concentration") or {}
        lines.append(f"季报重仓重叠 {num(c.get('sharedWeight'),'%')}，同跌 5% 假设损失 {num(c.get('shockLoss'))} 元，仅覆盖已披露部分。")
    stress = data.get("stress") or {}
    if stress.get("current"):
        lines.append(f"截至 {stress['end']}，120 日中最差 6 天平均变动 {num(stress['current']['mean'])} 元，仅作压力观察。")
    groups = (data.get("referenceGroups") or {}).get("groups")
    if groups:
        g = groups[0]
        lines.append(f"最大同向组 {g['name']}，当前 {g['current']}%，拟买后 {g['after']}%，同跌 5% 假设损失 {g['shockLoss']} 元。")
    q = data.get("tailQuality") or {}
    if q:
        lines.append(f"截至 {q.get('end')}，14:50 前齐全 {q.get('byCutoff')}/{q.get('sessions')} 天，缺 {q.get('missing')} 条，平均绝对误差 {num(q.get('mae'))} 个百分点。" + ("样本不足。" if q.get("complete",0)<20 else ""))
    lines.append("方向符合笔数："+"，".join(f"{h['days']} 日 {h['positive']}/{h['count']}" if h["count"] else f"{h['days']} 日未积累" for h in data.get("scorecard") or []))
    ma = data.get("ma500") or {}
    if "missing" in ma:
        lines.extend(["",f"### MA500 定投研究 · {ma['day']}（仅模拟）"])
        for symbol, item in ma["levels"].items():
            lines.append(f"- {item['name']}：收盘 {item['close']}，均线 {item['ma']}，偏离 {item['gap']}%")
        for code, item in ma["matches"].items():
            basis = "固定跟踪" if item["tracked"] else "相关窗口 "+"/".join(item["correlations"])
            lines.append(f"- {code}：{item['symbol']}，{basis}，模拟 {item['multiple']} 倍")
        if ma["missing"]:
            lines.append("缺失："+"、".join(ma["missing"]))
    lines.extend(["", "[今日决策](https://caiyingao.github.io/fund-quant/) · [组合研究](https://caiyingao.github.io/fund-quant/#research)"])
    return "\n\n".join(filter(None,lines)), datetime.fromisoformat(deadline).timestamp() if deadline else None
