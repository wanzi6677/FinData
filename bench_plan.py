"""Time six identical requests and three follow-ups on the local /plan endpoint."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from threading import Barrier

QUESTION = "过去60期涨幅最高的3只，每20期调仓"


def measure(gate):
    with closing(HTTPConnection("127.0.0.1",8770,timeout=35)) as client:
        gate.wait(timeout=5)
        tick=time.perf_counter()
        client.request("POST","/plan",json.dumps({"q":QUESTION}),
                       {"Origin":"http://127.0.0.1:8770","Content-Type":"application/json"})
        response=client.getresponse()
        plan=json.loads(response.read())
        elapsed=round(1000*(time.perf_counter()-tick),1)
        if response.status!=200 or plan!=dict(metric="momentum",lookback=60,hold=20,count=3):
            raise RuntimeError(plan)
        return response.getheader("X-Plan-Source"),elapsed


if __name__=="__main__":
    with ThreadPoolExecutor(6) as pool:
        print("Concurrent (source, ms):",list(pool.map(measure,[Barrier(6)]*6)))
    print("Follow-up (source, ms):",[measure(Barrier(1)) for _ in range(3)])
