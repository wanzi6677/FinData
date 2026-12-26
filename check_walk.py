import unittest
import json
import tempfile
import sqlite3
from contextlib import closing
from pathlib import Path
from experiment import run,rank,archive,restore,parse,validate
from eval_plan import TEST,training,label


class WalkTests(unittest.TestCase):
    def setUp(self):
        self.plan=label("momentum",20,20,1)
        self.stocks={c:{"prices":{f"{i:03}":100+s*i for i in range(90)}} for c,s in zip("ABC",(1,0,.5))}

    def simulate(self,cost=0):
        return run(self.stocks,self.plan,cost)["rounds"]

    def test_future_mutation(self):
        first=self.simulate()[0]
        self.stocks["B"]["prices"]["041"]=900
        updated=self.simulate()[0]
        self.assertEqual([r["code"] for r in first["rows"]],[r["code"] for r in updated["rows"]])
        self.assertNotEqual(first["b"],updated["b"])
        self.assertEqual((first["signal"],first["entry"],first["exit"]),("020","021","041"))

    def test_cost_and_benchmark(self):
        w=self.simulate(10)[0]
        self.assertAlmostEqual(w["a"],141/121*.999**2-1)
        self.assertAlmostEqual(w["b"],(141/121+1+120.5/110.5)/3*.999**2-1)

    def test_delayed_switch(self):
        del self.stocks["A"]["prices"]["041"]
        w=self.simulate()
        self.assertEqual(w[0]["exitDelay"],1)
        self.assertEqual(w[0]["exit"],w[1]["entry"])
        self.assertEqual(w[1]["rows"][0]["code"],"A")
        self.assertNotIn("A",[r["code"] for r in w[2]["rows"]])

    def test_ties(self):
        order=rank(self.stocks,["000","001","002"],"low_drawdown")
        self.assertEqual(order,[("A",0),("B",0),("C",0)])
        self.assertEqual(rank(self.stocks,["000","001","002"],"low_vol")[0][0],"B")

    def test_archive(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"runs.sqlite"
            record=run(self.stocks,self.plan,0)
            key=archive(path,record)
            self.assertEqual(archive(path,record),key)
            self.assertEqual(restore(path,key),record)
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone()[0],1)
                db.execute("UPDATE runs SET result='{}'")
            with self.assertRaises(ValueError):
                restore(path,key)

    def test_invalid(self):
        for patch in ({"count":True},{"metric":"other"},{"lookback":21},{"extra":1}):
            with self.assertRaises(ValueError):
                validate(self.plan|patch)
        with self.assertRaises(ValueError):
            parse("过去45期涨幅最高",lambda *a,**k:{"content":json.dumps(self.plan)})
        with self.assertRaises(ValueError):
            self.simulate(-1)

    def test_splits(self):
        rows=list(training())
        self.assertEqual(len(rows),81)
        targets=[label(*args) for _,*args in TEST]
        for row in rows:
            self.assertNotIn(json.loads(row["messages"][-1]["content"]),targets)


if __name__=="__main__":
    unittest.main()
