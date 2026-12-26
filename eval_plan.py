"""Build disjoint prompt splits and score the actual local planner."""
import json
import sys
import time
from itertools import product
from experiment import PROMPT,parse,validate
from research import chat

TRAIN={"momentum":"涨幅最大","low_vol":"波动率最低","low_drawdown":"最大回撤最小"}
TEST=[
 ("回看60个交易日，按涨幅从高到低取前3名，每20日再平衡","momentum",60,20,3),
 ("每60期换仓，选过去20期最平稳的2只，用波动率衡量","low_vol",20,60,2),
 ("过去120日最大回撤最小的一只，持有20个交易日","low_drawdown",120,20,1),
 ("每隔20天选两只，依据最近20天的涨幅降序排列","momentum",20,20,2),
 ("用60期收益标准差选最小的5个，调仓周期也为60期","low_vol",60,60,5),
 ("以20期为换仓间隔，按60期最大回撤从小到大取10个","low_drawdown",60,20,10),
 ("选近120期动量最强的5只，60期重新筛选","momentum",120,60,5),
 ("每20期重选，保留近120期波动最小的3只","low_vol",120,20,3),
 ("过去20期从高点跌下来最少的3只，每60期替换一次","low_drawdown",20,60,3),
]


def label(metric,n,h,k):
    return dict(metric=metric,lookback=n,hold=h,count=k)


def training():
    held={tuple(row[1:]) for row in TEST}
    for m,n,h,k in product(TRAIN,(20,60,120),(20,60),(1,2,3,5,10)):
        if (m,n,h,k) in held:
            continue
        q=f"按过去{n}期{TRAIN[m]}选{k}只，每{h}期调仓"
        yield {"messages":[dict(role="system",content=PROMPT),dict(role="user",content=q),
                           dict(role="assistant",content=json.dumps(validate(label(m,n,h,k))))]}


if __name__=="__main__":
    if "--live" not in sys.argv:
        for row in training():
            print(json.dumps(row,ensure_ascii=False))
    else:
        hits=0
        for q,*target in TEST:
            t=time.monotonic()
            try:
                result=parse(q,chat)
            except (ValueError,KeyError,OSError,IndexError,AttributeError,TypeError) as exc:
                result=str(exc)
            ok=result==label(*target)
            hits+=ok
            print(q,ok,round(time.monotonic()-t,2),"" if ok else result,flush=True)
        print("Exact plans:",hits,"/",len(TEST))
        sys.exit(hits!=len(TEST))
