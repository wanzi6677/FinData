"""One local worker, durable checkpoints at plan boundaries."""
import json
import logging
import sqlite3
import threading
import uuid
from contextlib import contextmanager, closing
from itertools import product

import experiment


class Studies:
    def __init__(self, path, stocks, dataset, demo):
        self.path, self.stocks, self.dataset, self.demo = path, stocks, dataset, demo
        self.grid = [dict(zip(experiment.FIELDS, values))
                     for values in product(*experiment.FIELDS.values()) if values[-1] < len(stocks)]
        self.scope = experiment.digest([dataset, demo, experiment.VERSION, self.grid])
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self.work, daemon=True)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    def start(self):
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS studies(
                id TEXT PRIMARY KEY, scope TEXT, bps INTEGER, state TEXT,
                results TEXT DEFAULT '[]', error TEXT DEFAULT '', attempt INTEGER DEFAULT 1,
                UNIQUE(scope,bps))""")
            db.execute("UPDATE studies SET state='queued' WHERE scope=? AND state='running'",(self.scope,))
        self.worker.start()
        self.wake.set()

    def close(self):
        self.stop.set()
        self.wake.set()
        self.worker.join()

    def submit(self, bps):
        if type(bps) is not int or not 0 <= bps <= 100:
            raise ValueError("成本必须为 0 至 100 的整数")
        with self.db() as db:
            db.execute("""INSERT INTO studies(id,scope,bps,state) VALUES(?,?,?,'queued')
                ON CONFLICT(scope,bps) DO UPDATE SET state='queued',error='',attempt=attempt+1
                WHERE state IN ('cancelled','failed')""",(uuid.uuid4().hex,self.scope,bps))
            job=db.execute("SELECT id FROM studies WHERE scope=? AND bps=?",(self.scope,bps)).fetchone()
        self.wake.set()
        return self.get(job["id"])

    def get(self, uid, details=False):
        with self.db() as db:
            job=db.execute("SELECT * FROM studies WHERE id=? AND scope=?",(uid,self.scope)).fetchone()
        if not job:
            raise ValueError("任务不存在或行情版本已改变")
        results=json.loads(job["results"])
        report={k:job[k] for k in ("id","bps","state","attempt","error")}
        report.update(done=len(results),total=len(self.grid))
        if details:
            report["results"]=results
        return report

    def cancel(self,uid,attempt):
        with self.db() as db:
            db.execute("""UPDATE studies SET state='cancelled' WHERE id=? AND scope=?
                AND attempt=? AND state IN ('queued','running')""",(uid,self.scope,attempt))
        return self.get(uid)

    def work(self):
        # ponytail: only one server process owns this SQLite queue.
        while not self.stop.is_set():
            self.wake.wait()
            self.wake.clear()
            while not self.stop.is_set():
                with self.db() as db:
                    job=db.execute("""SELECT * FROM studies WHERE scope=? AND state='queued'
                        ORDER BY rowid LIMIT 1""",(self.scope,)).fetchone()
                    if not job:
                        break
                    claimed=db.execute("""UPDATE studies SET state='running' WHERE id=?
                        AND attempt=? AND state='queued'""",(job["id"],job["attempt"])).rowcount
                if not claimed:
                    continue
                try:
                    self.execute(job)
                except Exception as exc:
                    logging.exception("Study failed: %s",job["id"])
                    message=str(exc) if isinstance(exc,ValueError) else "计算或归档失败，请检查服务日志"
                    with self.db() as db:
                        db.execute("""UPDATE studies SET state='failed',error=? WHERE id=?
                            AND attempt=? AND state='running'""",(message,job["id"],job["attempt"]))

    def execute(self,job):
        results=json.loads(job["results"])
        for plan in self.grid[len(results):]:
            if self.stop.is_set():
                return
            try:
                result=experiment.run(self.stocks,plan,job["bps"])
            except experiment.InsufficientData as exc:
                result=None
                results.append(dict(plan=plan,skip=str(exc)))
            else:
                result.update(dataset=self.dataset,demo=self.demo)
                windows=result["rounds"]
                last=windows[-1]
                key=experiment.digest(result)
                results.append(dict(plan=plan,id=key,start=windows[0]["entry"],end=last["exit"],
                                    count=len(windows),nav=last["nav"],base=last["base"]))
            state="done" if len(results)==len(self.grid) else "running"
            with self.db() as db:
                changed=db.execute("""UPDATE studies SET results=?,state=?
                    WHERE id=? AND attempt=? AND state='running'""",
                    (json.dumps(results),state,job["id"],job["attempt"])).rowcount
                if not changed:
                    return
                if result is not None:
                    experiment.save(db,key,result)
