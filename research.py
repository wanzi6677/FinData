"""Read-only historical price research. Python 3.11+."""
import json, math, os, sqlite3, sys, time
from contextlib import closing
from datetime import date
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from statistics import stdev, correlation
from sample import generate
import experiment
import planner

ROOT = Path(__file__).resolve().parent
PORT = int(os.getenv("FINAGENT_PORT") or 8770)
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


def create_app(stocks,log,demo=False,cache=False):
    import asyncio
    from contextlib import asynccontextmanager
    from fastapi import FastAPI, Request, Response
    from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
    from fastapi.exceptions import RequestValidationError
    from studies import Studies

    plans=planner.Planner(chat,planner.connect() if cache else None)
    dataset=experiment.digest(stocks)
    jobs=Studies(log,stocks,dataset,demo)
    dates=[d for s in stocks.values() for d in s["prices"]]
    meta=dict(names={k:v["name"] for k,v in stocks.items()},start=min(dates),end=max(dates),
              size=len(dates),demo=demo,grid=len(jobs.grid),scope=jobs.scope)

    @asynccontextmanager
    async def lifespan(app):
        jobs.start()
        try:
            yield
        finally:
            jobs.close()

    app=FastAPI(title="FinAgent",lifespan=lifespan,docs_url=None,redoc_url=None)

    @app.middleware("http")
    async def local(request: Request,call_next):
        h=request.headers
        host=f"127.0.0.1:{PORT}"
        if h.get("host")!=host or (request.method=="POST" and h.get("origin")!="http://"+host):
            return JSONResponse({"error":"只允许本机页面访问"},403)
        if request.method=="POST":
            size=h.get("content-length","")
            if not size.isdecimal() or len(size)>5 or not 0<int(size)<=5000:
                return JSONResponse({"error":"请求长度无效"},400)
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store"
        return response

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(KeyError)
    @app.exception_handler(ValueError)
    @app.exception_handler(TypeError)
    async def bad_input(request,exc):
        return JSONResponse({"error":str(exc) if type(exc)==ValueError else "请检查请求字段与格式"},400)

    @app.exception_handler(OSError)
    @app.exception_handler(HTTPException)
    @app.exception_handler(sqlite3.Error)
    @app.exception_handler(IndexError)
    @app.exception_handler(AttributeError)
    async def unavailable(request,exc):
        return JSONResponse({"error":"本机模型或归档服务不可用，请检查服务后重试"},503)

    @app.get("/")
    def home():
        return FileResponse(ROOT/"research.html")

    @app.get("/lab")
    def lab():
        return FileResponse(ROOT/"lab.html")

    import reports
    import annual_agent

    @app.get("/agent")
    def agent_page():
        return FileResponse(ROOT/"agent.html")

    @app.post("/agent/run")
    def agent_run(body:dict):
        return annual_agent.run(body["q"],stocks,chat)

    @app.get("/reports")
    def report_page():
        return FileResponse(ROOT/"reports.html")

    @app.get("/reports/catalog")
    def report_catalog():
        return reports.catalog()

    @app.get("/reports/pdf/{key}")
    def report_pdf(key:str):
        if key not in reports.REPORTS:
            raise ValueError("未收录此报告")
        pdf=reports.DATA/(key+".pdf")
        if not pdf.is_file():
            return JSONResponse({"error":"请先下载年报"},404)
        return FileResponse(pdf,media_type="application/pdf")

    @app.post("/reports/search")
    def report_search(body:dict):
        try:
            return reports.ask(body["key"],body["q"],chat,body.get("generate",True))
        except ImportError:
            return JSONResponse({"error":"请安装 requirements-rag.txt 中的依赖"},503)

    @app.get("/universe")
    def universe():
        return meta

    @app.post("/plan")
    def plan(req:dict,response:Response):
        value,source=plans.resolve(req["q"])
        response.headers["X-Plan-Source"]=source
        return value

    @app.post("/run")
    def run(req:dict):
        result=experiment.run(stocks,req["plan"],req["bps"])
        result.update(dataset=dataset,demo=demo)
        return dict(id=experiment.archive(log,result),result=result)

    @app.post("/restore")
    def restore(req:dict):
        return dict(id=req["id"],result=experiment.restore(log,req["id"]))

    @app.post("/compare")
    def compare_pair(req:dict):
        return compare(stocks,req["a"],req["b"],req["start"],req["end"])

    @app.post("/ask")
    def ask(req:dict):
        tick=time.monotonic()
        name,via=route(req["q"])
        return dict(name=name,via=via,seconds=round(time.monotonic()-tick,2))

    @app.post("/studies",status_code=202)
    def submit(req:dict):
        return jobs.submit(req["bps"])

    @app.get("/studies/{uid}")
    def detail(uid:str):
        return jobs.get(uid,details=True)

    @app.post("/studies/{uid}/cancel")
    def cancel(uid:str,req:dict):
        if type(req["attempt"])!=int:
            raise ValueError("请指定任务轮次")
        return jobs.cancel(uid,req["attempt"])

    @app.get("/studies/{uid}/events")
    async def events(uid:str):
        first=await asyncio.to_thread(jobs.get,uid)
        async def stream():
            last=None
            current=first
            while True:
                if current!=last:
                    yield "data: "+json.dumps(current)+"\n\n"
                if current["state"] not in ("queued","running"):
                    return
                last=current
                await asyncio.sleep(.2)
                current=await asyncio.to_thread(jobs.get,uid)
        return StreamingResponse(stream(),media_type="text/event-stream")

    return app


if __name__=="__main__":
    import uvicorn
    cfg=ROOT/".local-path"
    demo="--demo" in sys.argv or not cfg.exists()
    stocks=load(generate(ROOT/".demo"/"sample.db") if demo else Path(cfg.read_text("utf-8-sig").strip()))
    log=ROOT/(".demo-runs.sqlite" if demo else ".runs.sqlite")
    if PORT != 8770:
        log=log.with_stem(f"{log.stem}-{PORT}")
    uvicorn.run(create_app(stocks,log,demo,"--cache" in sys.argv),host="127.0.0.1",port=PORT)
