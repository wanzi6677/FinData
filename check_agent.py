"""Offline tool safety, finance arithmetic and failure-path checks."""
import json
from decimal import Decimal
import unittest
from unittest.mock import Mock, patch

import annual_agent as a


def call(metrics, sessions=0, yoy=False, name="study"):
    args = json.dumps(dict(metrics=metrics, sessions=sessions, yoy=yoy))
    return {"tool_calls":[{"function":{"name":name, "arguments":args}}]}


class Agent(unittest.TestCase):
    def test_recall_by_filing_and_page(self):
        from eval_agent import evidence_at_3
        base = {"2023":{"final":[11,11,7]}, "2024":{"final":[3,4,5,11]}}
        score = evidence_at_3({("2023",11), ("2024",11)}, base, "final")
        self.assertEqual(score, {"recall":0.5, "missing":[("2024",11)]})

    def test_reject(self):
        for q in [None, [], "宁德时代营收", "查比亚迪2025年营收", "比亚迪2023年营收同比",
                  "两家2024年利润预测", "宁德时代与000001在2024年营收", "两家2023和2024年营收",
                  "两家2024年研发投入及披露前5日行情", "宁德时代2024年电池业务营收",
                  "2024年年报营收", "宁德时代2024年营收及7天回撤", "两家2024年火星飞船销售额",
                  "比亚迪2024年营收和净利润","宁德时代和特斯拉2024年营收",
                  "两家2024年营收和毛利率", "比亚迪2024年营业收入及行情"]:
            model = Mock()
            with self.subTest(q=q), self.assertRaises(ValueError):
                a.run(q, {}, model)
            model.assert_not_called()

    def test_plan_retry(self):
        q = "比亚迪2024年营收"
        for bad in [call(["营收"], name="other"), call(["营收"], sessions=5),
                    call(["营收","营收"]), call(["研发投入"]), call(["营收"],yoy=1),
                    call(["营收"],sessions=False), {}, {"tool_calls":[]}]:
            model = Mock(side_effect=[bad,call(["营收"])])
            trace = Mock()
            self.assertEqual(a.choose(q,a.constraints(q,"2024"),model,trace)["metrics"],["营收"])
            self.assertEqual(model.call_count,2)
            self.assertEqual(trace.call_args.args[0],"study")

    def test_model_selects_within_theme(self):
        q = "两家公司2024年研发能力"
        model = Mock(return_value=call(["研发人数","研发投入"]))
        self.assertEqual(a.choose(q,a.constraints(q,"2024"),model,Mock())["metrics"],["研发人数","研发投入"])
        model = Mock(return_value=call(["营收"]))
        self.assertEqual(a.choose(q,a.constraints(q,"2024"),model,Mock())["metrics"],["研发强度"])
        self.assertEqual(model.call_count,2)

    def test_model_outage(self):
        model = Mock(side_effect=TimeoutError)
        q = "比亚迪2024年经营现金流"
        self.assertEqual(a.choose(q,a.constraints(q,"2024"),model,Mock())["metrics"],["经营现金流"])
        model.assert_called_once()

    @patch("annual_agent.read_page")
    @patch("reports.retrieve")
    def test_recheck_pdf(self, retrieve, read):
        key="300750-2024"
        row="营业收入（千元） 1,234 1,555"
        retrieve.return_value=dict(key=key,top_pages={"final":[9,10]},counts=[20,20,30,12],
            hits=[dict(page=i,content=row,value="1,234 千元") for i in (9,10)])
        read.side_effect=[row.replace("千元","万元"),row]
        v,ref=a.fact(key,"营收",Mock())
        self.assertEqual((v,ref["page"]),(1234000,10))
        read.side_effect=None
        read.return_value="营业收入（千元） 9,999 1,555"
        with self.assertRaises(ValueError):
            a.fact(key,"营收",Mock())
        retrieve.return_value["key"]="300750-2023"
        read.return_value=row
        with self.assertRaises(ValueError):
            a.fact(key,"营收",Mock())

    @patch("annual_agent.fact")
    def test_reuse_and_units(self, fact):
        def value(key,metric,trace):
            values={"2023":{"营收":100,"研发投入":10},"2024":{"营收":125,"研发投入":15}}
            return Decimal(values[key[-4:]][metric]),dict(key=key)
        fact.side_effect=value
        model=Mock(return_value=call(["研发强度","营收"],yoy=True))
        data=a.run("宁德时代2024年研发强度、营收同比",{},model)
        self.assertEqual(fact.call_count,4)
        self.assertEqual([r["change"] for r in data["rows"]],["+2.00 个百分点","+25.00%"])
        self.assertEqual(len(set(data["rows"][0]["refs"])),4)

    @patch("annual_agent.fact")
    def test_partial(self,fact):
        fact.side_effect=[(Decimal(23),dict(page=1)),ValueError("缺少证据")]
        data=a.run("两家2024年营收和披露后5个交易日行情",{},Mock(side_effect=TimeoutError))
        self.assertEqual(len(data["rows"]),1)
        self.assertEqual(len(data["errors"]),2)
        self.assertIsNone(data["market"])

    @patch("annual_agent.fact")
    def test_observe_then_lookup(self, fact):
        fact.side_effect=[(Decimal(x),{}) for x in (50000000,100000000,1200)]
        second={"tool_calls":[{"function":{"name":"lookup_extra","arguments":json.dumps(
            {"company":"宁德时代","metric":"研发人数"})}}]}
        model=Mock(side_effect=[call(["营收"]),second])
        data=a.run("比较两家2024年营收，补查较低一方的研发人数",{},model)
        self.assertEqual(model.call_count,2)
        self.assertIn("已核实",model.call_args.args[0][1]["content"])
        self.assertEqual(fact.call_args.args[:2],("300750-2024","研发人数"))
        self.assertEqual(data["rows"][-1]["value"],"1,200 人")
        self.assertEqual(data["rows"][-1]["refs"],[3])
        self.assertIn("lookup_extra",[s["tool"] for s in data["steps"]])

    def test_followup_guards(self):
        rows=[dict(company=company,metric="研发强度",value=v)
              for company,v in zip(a.NAMES.values(),["10.50%","9.90%"])]
        wrong={"tool_calls":[{"function":{"name":"lookup_extra","arguments":json.dumps(
            {"company":"比亚迪","metric":"研发人数"})}}]}
        model=Mock(return_value=wrong)
        trace=Mock()
        self.assertEqual(a.follow_up("较高一方的研发人数",rows,["研发人数"],model,trace),
                         ("宁德时代","研发人数"))
        self.assertEqual(trace.call_args.args[0],"rules")
        rows[1]["value"]="10.50%"
        self.assertIsNone(a.follow_up("较高一方的研发人数",rows,["研发人数"],model,trace))
        model.assert_called_once()
        for tail in ["较低一方的营业收入","较高一方的股价","另一个公司的数据"]:
            with self.assertRaises(ValueError):
                a.run("比较两家2024年营收，补查"+tail,{},model)

    @patch("annual_agent.fact")
    def test_market_driven_lookup(self, fact):
        fact.return_value = Decimal(100), {}
        q = "两家2024年营收及披露后5个交易日行情，补查涨跌幅较高一方的研发人数"
        stocks = {"sz"+c: dict(name=name, prices={f"2025-03-{26+i}":100-i*step for i in range(6)})
                  for (c,name),step in zip(a.NAMES.items(), (1,2))}
        model = Mock(side_effect=TimeoutError)
        for metric, company in [("涨跌幅","宁德时代"), ("最大回撤","比亚迪")]:
            data = a.run(q.replace("涨跌幅",metric),stocks,model)
            self.assertFalse(data["errors"])
            self.assertEqual(data["rows"][-1]["company"],company)
            self.assertEqual(data["rows"][-1]["refs"],[3])
            trace = [s["tool"] for s in data["steps"]]
            self.assertLess(trace.index("market"),trace.index("observe"))
        with self.assertRaises(ValueError):
            a.run(q.replace("及披露后5个交易日行情",""),stocks,model)
        for close in (95,150,None):
            prices = stocks["sz002594"]["prices"]
            if close is None:
                prices.pop("2025-03-31")
            else:
                prices["2025-03-31"] = close
            result = a.run(q,stocks,model)
            self.assertEqual(len(result["rows"]),2)
            self.assertIn("无法确定补查对象",result["errors"])
            self.assertNotIn("observe",[s["tool"] for s in result["steps"]])

    def test_no_lookahead(self):
        codes=list(a.NAMES)
        stocks={"sz"+c:dict(name=a.NAMES[c],prices={f"2025-03-{i:02d}":v for i,v in
                enumerate((1000,400,10,5,12,9,11,12,15,500),1)}) for c in codes}
        del stocks["sz"+codes[1]]["prices"]["2025-03-04"]
        result=a.market(stocks,codes,"2025-03-02",5)
        self.assertEqual((result["start"],result["end"]),("2025-03-03","2025-03-09"))
        self.assertEqual(result["rows"][0]["change"],"+50.00%")
        self.assertEqual(result["rows"][0]["drawdown"],"25.00%")
        with self.assertRaises(ValueError):
            a.market(stocks,codes,"2025-03-06",5)


if __name__=="__main__":
    unittest.main()
