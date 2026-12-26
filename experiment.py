"""Walk-forward research on a fixed historical universe."""
import hashlib
import json
import math
import re
from collections import Counter
import sqlite3
from contextlib import closing
from statistics import stdev

VERSION = "walk-v1"
METRICS = ("momentum", "low_vol", "low_drawdown")
FIELDS = {"metric":METRICS, "lookback":(20,60,120), "hold":(20,60), "count":(1,2,3,5,10)}
SCHEMA = {"type":"object","properties":{
    k:{"type":"string" if k=="metric" else "integer","enum":list(v)}
    for k,v in FIELDS.items()},"required":list(FIELDS),"additionalProperties":False}
PROMPT = """将历史横截面研究需求转为 JSON。metric 为 momentum（涨幅最大），low_vol（波动最小），low_drawdown（最大回撤最小）。lookback 是过去的期数，hold 是调仓间隔，count 是每次选几只。只返回 JSON。/no_think"""


def validate(plan):
    if type(plan)!=dict or plan.keys()!=FIELDS.keys():
        raise ValueError("研究参数不完整或包含多余字段")
    for k,options in FIELDS.items():
        if type(plan[k])!=type(options[0]) or plan[k] not in options:
            raise ValueError("不支持的参数 "+k)
    return plan


def check_question(q):
    if not isinstance(q,str) or not 1<=len(q.strip())<=200:
        raise ValueError("请输入 1 至 200 字的研究需求")
    if any(w in q for w in ("预测","建议","明天","实时","财报","公告","市盈率","利润","估值","收益最低","波动最大","跌幅最大")):
        raise ValueError("仅支持历史涨幅最高、波动最低、回撤最小三种规则")


def parse(q,chat):
    check_question(q)
    reply=chat([dict(role="system",content=PROMPT),dict(role="user",content=q)],
        response_format={"type":"json_schema","json_schema":{"name":"screen","strict":True,"schema":SCHEMA}})
    return check_plan(q,json.loads(reply["content"].split("</think>")[-1].strip()))


def check_plan(q,plan):
    validate(plan)
    numbers=Counter(int(v) for v in re.findall(r"\d+",q))
    expected=Counter(plan[k] for k in ("lookback","hold","count"))
    if numbers-expected:
        raise ValueError("计划未覆盖输入数字，请检查期数和选取数量，或手动设置")
    return plan


def score(prices,metric):
    if metric=="momentum":
        return prices[-1]/prices[0]-1
    if metric=="low_vol":
        return stdev(b/a-1 for a,b in zip(prices,prices[1:]))*math.sqrt(252)
    peak=prices[0]
    loss=0
    for price in prices:
        peak=max(price,peak)
        loss=max(loss,1-price/peak)
    return loss


def rank(stocks,dates,metric):
    values=[]
    for code,stock in stocks.items():
        p=stock["prices"]
        if all(d in p for d in dates):
            values.append((code,score([p[d] for d in dates],metric)))
    return sorted(values,key=lambda v:(-v[1] if metric=="momentum" else v[1],v[0]))


class InsufficientData(ValueError):
    pass


def run(stocks,plan,bps):
    validate(plan)
    if type(bps)!=int or not 0<=bps<=100:
        raise ValueError("单边成本须为 0 至 100 个基点的整数")
    days=sorted({d for s in stocks.values() for d in s["prices"]})
    n,h,k=plan["lookback"],plan["hold"],plan["count"]
    if k>=len(stocks):
        raise ValueError("选取数量须小于股票池规模")
    rounds=[]
    strategy=benchmark=1
    # Full liquidation and reinvestment per period, including unchanged holdings.
    cost=(1-bps/10000)**2
    t=n
    previous=set()
    schedule=[]
    while t+1<len(days):
        observed=days[t-n:t+1]
        ranking=rank(stocks,observed,plan["metric"])
        if len(ranking)<=k:
            raise InsufficientData(days[t]+" 有效标的不足，无法形成对照组")
        current={code for code,_ in ranking}
        # Freeze ranks at the signal. Delay the entire rebalance until both books can trade.
        required=current|previous
        i=next((j for j in range(t+1,len(days))
                if all(days[j] in stocks[c]["prices"] for c in required)),None)
        if i is None:
            break
        schedule.append((t,i,ranking))
        previous=current
        t=i+h-1
    for (t,i,ranking),(_,j,_) in zip(schedule,schedule[1:]):
        entry,exit_day=days[i],days[j]
        evidence=[]
        for code,value in ranking:
            p=stocks[code]["prices"]
            if entry not in p or exit_day not in p:
                raise ValueError(code+" 缺少成交日价格，中止研究以避免按未来数据筛选")
            evidence.append(dict(code=code,score=value,buy=p[entry],sell=p[exit_day],
                                 ret=p[exit_day]/p[entry]-1))
        def net(rows):
            return (1+math.fsum(row["ret"] for row in rows)/len(rows))*cost-1
        a,b=net(evidence[:k]),net(evidence)
        strategy*=1+a
        benchmark*=1+b
        rounds.append(dict(start=days[t-n],signal=days[t],delay=i-t-1,exitDelay=j-i-h,entry=entry,exit=exit_day,
                           rows=evidence,a=a,b=b,nav=strategy,base=benchmark))
    if not rounds:
        raise InsufficientData("没有完整验证窗口，请缩短回看或持有期")
    return dict(plan=plan,bps=bps,rounds=rounds,version=VERSION,
                wins=sum(w["a"]>w["b"] for w in rounds))


def digest(value):
    raw=json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def save(db,key,report):
    db.execute("CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, result TEXT NOT NULL)")
    db.execute("INSERT OR IGNORE INTO runs VALUES (?,?)",(key,json.dumps(report,allow_nan=False)))


def archive(path,report):
    key=digest(report)
    with closing(sqlite3.connect(path)) as db, db:
        save(db,key,report)
    return key


def restore(path,key):
    if not isinstance(key,str) or not path.exists():
        raise ValueError("找不到实验记录")
    with closing(sqlite3.connect(path)) as db:
        row=db.execute("SELECT result FROM runs WHERE id=?",(key,)).fetchone()
    if not row or digest(json.loads(row[0]))!=key:
        raise ValueError("记录不存在或内容校验失败")
    return json.loads(row[0])
