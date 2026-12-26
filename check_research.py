import unittest, math, sys, tempfile
from datetime import date,timedelta
from research import compare,drawdown,route,load,generate,Path

class Checks(unittest.TestCase):
    def pair(self,a,b):
        ds=[str(date(2025,1,30)+timedelta(days=i)) for i in range(len(a))]
        data={k:{"prices":{d:v for d,v in zip(ds,s) if v is not None}} for k,s in zip("ab",[a,b])}
        return compare(data,"a","b",ds[0],ds[-1])

    def test_alignment(self):
        r=self.pair([1,2,3],[1,None,3])
        self.assertEqual(r["excluded"],[["2025-01-31"],[]])
        self.assertEqual(r["vol"],[None,None])
        with self.assertRaises(ValueError):
            self.pair([1,2],[1,None])

    def test_risk(self):
        self.assertEqual(drawdown([10,20,10,19,20],"abcde"),dict(loss=.5,peak="b",bottom="c",recovery="e"))
        self.assertIsNone(drawdown([1,2,1],"abc")["recovery"])

    def test_months(self):
        r=self.pair([10,11,9,13],[12,13,15,13])
        for k in range(2):
            self.assertAlmostEqual(math.prod(1+m["ret"][k] for m in r["months"]),1+r["returns"][k])

    def test_window(self):
        for n in (60,61,65):
            r=self.pair(range(1,n+1),[3]*n)
            self.assertEqual((r["wins"],r["windows"]),(n-60,n-60))
            self.assertIsNone(r["corr"])

    def test_shock(self):
        r=self.pair([10,8,8.8],[10,11,11])
        self.assertEqual(r["flagged"],[0])
        self.assertAlmostEqual(r["sensitivity"][0],.1)
        self.assertAlmostEqual(r["sensitivity"][1],0)
        self.assertAlmostEqual(r["vol"][0],.3*math.sqrt(126))

    def test_routing(self):
        self.assertEqual(route("为什么下跌",lambda _:self.fail())[0],"unavailable")
        self.assertEqual(route("最大回撤",lambda _:"unknown"),("risk","关键词回退"))
        self.assertEqual(route("相关性",lambda _:"volatility"),("volatility","本地模型"))

    def test_database(self):
        with tempfile.TemporaryDirectory() as folder:
            db=generate(Path(folder)/"sample.db")
            self.assertEqual(len(load(db)),4)

if __name__=="__main__":
    if "--live" in sys.argv:
        cases=[("谁的涨幅更高","returns"),("最大回撤后多久才回到前高","risk"),
               ("日收益之间的相关系数是多少","volatility"),("哪一个月表现最悬殊","monthly"),
               ("滚动60期的胜率是多少","rolling"),("为什么下跌","unavailable")]
        for q,target in cases:
            result=route(q)
            print(q,target,result,flush=True)
            if result!=(target,"范围检查" if target=="unavailable" else "本地模型"):
                sys.exit(1)
    else:
        unittest.main()
