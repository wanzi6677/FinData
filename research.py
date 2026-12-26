"""Read-only historical price research. Python 3.11+."""
import json, math, sqlite3, sys, time
from contextlib import closing
from datetime import date
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import stdev, correlation
from sample import generate
import experiment
import planner

ROOT = Path(__file__).resolve().parent
TOOLS = {
    "returns": "区间涨跌幅、谁表现好、收益差",
    "risk": "最大回撤、峰谷与恢复日期",
    "volatility": "收益波动率和两者相关系数",
    "monthly": "月份、逐月差距和分段表现",
    "rolling": "滚动60期胜率、不同买入时间下的表现稳定性",
    "unavailable": "超出行情能力，例如财报、消息、原因、预测、买卖建议"
}


def load(path):
    stocks = {}
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        for code,name in db.execute("SELECT symbol,name FROM stocks ORDER BY symbol"):
            stocks[code] = {"name":name, "prices":{}}
        for code,day,price in db.execute("SELECT symbol,date,close FROM prices ORDER BY date"):
            if code not in stocks:
                continue
            prices = stocks[code]["prices"]
            if (date.fromisoformat(day).isoformat()!=day or day in prices or
                    not isinstance(price,(int,float)) or not math.isfinite(price) or price<=0):
                raise ValueError(f"行情无效 {code} {day}")
            prices[day] = price
    if len(stocks)<2 or not all(s["prices"] for s in stocks.values()):
        raise ValueError("至少需要两只有行情的标的")
    return stocks


def drawdown(values, dates):
    peak = low = high = 0
    worst = 0
    for i,v in enumerate(values):
        if v>=values[peak]:
            peak=i
        loss=1-v/values[peak]
        if loss>worst:
            worst,high,low=loss,peak,i
    recovery=next((dates[i] for i in range(low+1,len(values)) if values[i]>=values[high]),None) if worst else None
    return dict(loss=worst,peak=dates[high],bottom=dates[low],recovery=recovery)


def compare(stocks,a,b,start,end):
    if a==b or a not in stocks or b not in stocks:
        raise ValueError("请选择两个不同标的")
    if date.fromisoformat(start)>date.fromisoformat(end):
        raise ValueError("起止日期顺序有误")
    x,y=(stocks[k]["prices"] for k in (a,b))
    days=sorted(d for d in x.keys() & y.keys() if start<=d<=end)
    if len(days)<2:
        raise ValueError("共同交易日不足两天，请扩大区间")
    series=[[p[d] for d in days] for p in (x,y)]
    changes=[[v/u-1 for u,v in zip(s,s[1:])] for s in series]
    flagged=[i for i,pair in enumerate(zip(*changes)) if max(map(abs,pair))>=.2-1e-12]
    sensitivity=[math.prod(1+r for i,r in enumerate(c) if i not in flagged)-1 for c in changes]
    vol=[stdev(c)*math.sqrt(252) if len(c)>1 else None for c in changes]
    corr=correlation(*changes) if all(vol) else None
    months=[]
    for i,d in enumerate(days):
        if i==len(days)-1 or d[:7]!=days[i+1][:7]:
            j=months[-1]["index"] if months else 0
            if i>j:
                months.append(dict(index=i,start=days[j],end=d,ret=[s[i]/s[j]-1 for s in series]))
    windows=[(series[0][i]/series[0][i-60]-series[1][i]/series[1][i-60]) for i in range(60,len(days))]
    return dict(days=days,series=series,excluded=[sorted(d for d in p.keys()-q.keys() if start<=d<=end)
                for p,q in ((x,y),(y,x))],returns=[s[-1]/s[0]-1 for s in series],
                risks=[drawdown(s,days) for s in series],vol=vol,corr=corr,months=months,
                flagged=flagged,sensitivity=sensitivity,windows=len(windows),wins=sum(v>0 for v in windows))


def local_plan(question):
    tools=[dict(type="function",function=dict(name=k,description=v,
           parameters={"type":"object","properties":{},"additionalProperties":False})) for k,v in TOOLS.items()]
    reply=chat([dict(role="system",content="只选择一个最相关的分析工具，不回答问题，不要传参数。仅支持已选区间的两只股票。/no_think"),
                dict(role="user",content=question)],tools=tools)
    calls=reply["tool_calls"]
    fn=calls[0]["function"]
    if len(calls)!=1 or fn["name"] not in TOOLS or json.loads(fn["arguments"])!={}:
        raise ValueError("无效工具")
    return fn["name"]


def chat(messages,**options):
    body=json.dumps(dict(model=planner.MODEL,temperature=0,max_tokens=400,messages=messages,**options))
    with closing(HTTPConnection("127.0.0.1",1234,timeout=18)) as c:
        c.request("POST","/v1/chat/completions",body,{"Content-Type":"application/json"})
        r=c.getresponse()
        if r.status!=200:
            raise ValueError("本地模型不可用")
        reply=json.loads(r.read(100000))
    return reply["choices"][0]["message"]


def route(q,planner=local_plan):
    if not isinstance(q,str) or not 1<=len(q.strip())<=300:
        raise ValueError("请输入 1 至 300 字的问题")
    if any(w in q for w in ("财报","利润","为什么","原因","预测","建议","明天","新闻","营收","估值","买入","卖出","实时","公告")):
        return "unavailable","范围检查"
    try:
        name=planner(q)
        if name in TOOLS:
            return name,"本地模型"
    except (OSError,HTTPException,ValueError,KeyError,IndexError,TypeError):
        pass
    for name,words in [("rolling","滚动 胜率 稳定"),("monthly","月"),("risk","回撤 恢复 跌幅"),
                       ("volatility","波动 相关"),("returns","收益 涨幅 表现 跑赢")]:
        if any(w in q for w in words.split()):
            return name,"关键词回退"
    return "unavailable","关键词回退"


class Handler(BaseHTTPRequestHandler):
    def send(self,value,status=200,source=None):
        html=isinstance(value,bytes)
        data=value if html else json.dumps(value,allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",("text/html" if html else "application/json")+"; charset=utf-8")
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        if source:
            self.send_header("X-Plan-Source",source)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host")!="127.0.0.1:8770":
            return self.send_error(403)
        if self.path=="/":
            self.send((ROOT/"research.html").read_bytes())
        elif self.path=="/lab":
            self.send((ROOT/"lab.html").read_bytes())
        elif self.path=="/universe":
            self.send(meta)
        else:
            self.send_error(404)

    def do_POST(self):
        if self.headers.get("Origin")!="http://127.0.0.1:8770":
            return self.send_error(403)
        try:
            n=int(self.headers.get("Content-Length",0))
            if not 0<n<=5000:
                raise ValueError("请求长度无效")
            req=json.loads(self.rfile.read(n))
            if not isinstance(req,dict):
                raise ValueError("请求需要 JSON 对象")
            if self.path=="/plan":
                plan,source=plans.resolve(req["q"])
                self.send(plan,source=source)
            elif self.path=="/run":
                result=experiment.run(stocks,req["plan"],req["bps"])
                result.update(dataset=dataset,demo=demo)
                self.send(dict(id=experiment.archive(log,result),result=result))
            elif self.path=="/restore":
                self.send(dict(id=req["id"],result=experiment.restore(log,req["id"])))
            elif self.path=="/compare":
                self.send(compare(stocks,req["a"],req["b"],req["start"],req["end"]))
            elif self.path=="/ask":
                tick=time.monotonic()
                name,via=route(req["q"])
                self.send(dict(name=name,via=via,seconds=round(time.monotonic()-tick,2)))
            else:
                self.send_error(404)
        except (OSError,HTTPException,IndexError,AttributeError,sqlite3.Error):
            self.send({"error":"本机模型或归档服务不可用，请检查服务后重试"},503)
        except (TypeError,ValueError,KeyError) as exc:
            self.send({"error":str(exc)},400)


if __name__=="__main__":
    plans=planner.Planner(chat,planner.connect() if "--cache" in sys.argv else None)
    cfg=ROOT/".local-path"
    demo="--demo" in sys.argv or not cfg.exists()
    stocks=load(generate(ROOT/".demo"/"sample.db") if demo else Path(cfg.read_text("utf-8-sig").strip()))
    dataset=experiment.digest(stocks)
    log=ROOT/(".demo-runs.sqlite" if demo else ".runs.sqlite")
    dates=[d for s in stocks.values() for d in s["prices"]]
    meta=dict(names={k:v["name"] for k,v in stocks.items()},start=min(dates),end=max(dates),size=len(dates),demo=demo)
    with ThreadingHTTPServer(("127.0.0.1",8770),Handler) as server:
        print("http://127.0.0.1:8770/",flush=True)
        server.serve_forever()
