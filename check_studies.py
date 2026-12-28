import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import experiment
import research
from studies import Studies


class StudyTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log=Path(tmp.name)/"runs.sqlite"
        self.stocks=research.load(research.generate(Path(tmp.name)/"demo.db"))

    def start(self,dataset="sample"):
        jobs=Studies(self.log,self.stocks,dataset,True)
        jobs.start()
        self.addCleanup(jobs.close)
        return jobs

    def wait(self,jobs,uid):
        for _ in range(500):
            j=jobs.get(uid,True)
            if j["state"] not in ("queued","running"):
                return j
            time.sleep(.02)
        self.fail("worker timeout")

    def test_parallel(self):
        jobs=self.start()
        with ThreadPoolExecutor(8) as pool:
            ids={j["id"] for j in pool.map(jobs.submit,[5]*8)}
        self.assertEqual(len(ids),1)
        uid=ids.pop()
        j=self.wait(jobs,uid)
        self.assertEqual(j["state"],"done")
        self.assertEqual(j["done"],54)
        self.assertTrue(any("skip" in v for v in j["results"]))
        for row in j["results"]:
            if "id" in row:
                self.assertEqual(experiment.restore(self.log,row["id"])["plan"],row["plan"])
        self.assertEqual(jobs.submit(5)["id"],uid)
        self.assertEqual(jobs.cancel(uid,1)["state"],"done")

    def test_cancel_and_stale_attempt(self):
        jobs=self.start()
        blocked,release=threading.Event(),threading.Event()
        original=experiment.run
        def slow(*args):
            blocked.set()
            release.wait(3)
            return original(*args)
        with patch("experiment.run",slow):
            uid=jobs.submit(6)["id"]
            self.assertTrue(blocked.wait(3))
            other=jobs.submit(9)["id"]
            self.assertEqual(jobs.cancel(other,1)["state"],"cancelled")
            self.assertEqual(jobs.cancel(uid,1)["state"],"cancelled")
            self.assertEqual(jobs.submit(6)["attempt"],2)
            self.assertEqual(jobs.cancel(uid,1)["state"],"queued")
            release.set()
        self.assertEqual(self.wait(jobs,uid)["state"],"done")

    def test_failure_and_atomic_retry(self):
        jobs=self.start()
        with self.assertLogs(level="ERROR"), patch("experiment.save",side_effect=RuntimeError("disk")):
            uid=jobs.submit(7)["id"]
            result=self.wait(jobs,uid)
        self.assertEqual((result["state"],result["done"]),("failed",0))
        self.assertEqual(jobs.submit(7)["attempt"],2)
        self.assertEqual(self.wait(jobs,uid)["state"],"done")

    def test_restart_and_isolation(self):
        jobs=self.start()
        original=experiment.run
        def stop(*args):
            jobs.stop.set()
            return original(*args)
        with patch("experiment.run",stop):
            uid=jobs.submit(8)["id"]
            jobs.worker.join(3)
        self.assertEqual(jobs.get(uid)["done"],1)
        with patch("experiment.run",wraps=original) as run:
            resumed=self.start()
            self.assertEqual(self.wait(resumed,uid)["state"],"done")
            self.assertEqual(run.call_count,53)
        resumed.close()
        with self.assertRaises(ValueError):
            self.start("changed").get(uid)

    def test_http(self):
        origin=f"http://127.0.0.1:{research.PORT}"
        with TestClient(research.create_app(self.stocks,self.log,True),base_url=origin) as c:
            self.assertEqual(c.post("/studies",json={"bps":1}).status_code,403)
            other = {"Origin":f"http://127.0.0.1:{research.PORT+1}"}
            self.assertEqual(c.post("/studies",json={"bps":1},headers=other).status_code,403)
            c.headers["Origin"]=origin
            for bad in (True,1.5,-1,101,"5"):
                self.assertEqual(c.post("/studies",json={"bps":bad}).status_code,400)
            res=c.post("/studies",json={"bps":5})
            self.assertEqual(res.status_code,202)
            url="/studies/"+res.json()["id"]
            events=c.get(url+"/events")
            self.assertTrue(events.headers["content-type"].startswith("text/event-stream"))
            last=json.loads(events.text.strip().split("data: ")[-1])
            self.assertEqual(last["state"],"done")
            result=c.get(url).json()["results"][0]
            snapshot=c.post("/restore",json={"id":result["id"]}).json()
            self.assertEqual(snapshot["result"]["plan"],result["plan"])


if __name__=="__main__":
    unittest.main()
