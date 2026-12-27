"""Fast regression tests without any model, network or private data dependency."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
import reports
import research


KEY="300750-2024"


class Reports(unittest.TestCase):
    def test_scope(self):
        for q in ["","？",None,4,"上"*121,"宁德时代2023年的营收","比亚迪净利润",
                  "002594年报","000001的营收","2024和2023年分别多少"]:
            with self.subTest(q=q), self.assertRaises(ValueError):
                reports.query_info(KEY,q)
        for key in ["../x",None,"300750-2025",[]]:
            with self.assertRaises(ValueError):
                reports.query_info(key,"收入")

    def test_shortcuts_are_narrow(self):
        for q in ["宁德时代2024年报的营收是多少？","年度营收是多少？","营业收入","请问营收"]:
            self.assertEqual(reports.query_info(KEY,q)[1],"营业收入")
        for q in ["第一季度的营收","营收增长了多少","汽车业务营收","研发人员数量占比","营收和净利"]:
            self.assertIsNone(reports.query_info(KEY,q)[1])
        self.assertEqual(reports.query_info(KEY,"主营业务有哪些？")[0],"公司从事的主要业务")

    def test_units_and_broken_lines(self):
        self.assertEqual(reports.row_value("营业收\n入（万\n元） 40,091,704.49 32,859,398.75","营业收入"),
                         "40,091,704.49 万元")
        self.assertEqual(reports.row_value("研发人员数量（人） 20,346 20,604","研发人员数量"),"20,346 人")
        for text in ["营业收入 23,341","营业收入（千元） 23,34","营业收入（千元） 22,123%","营业成本（元） 23,341"]:
            self.assertIsNone(reports.row_value(text,"营业收入"))

    def test_no_model_on_missing_row(self):
        chat=Mock()
        result=dict(label="营业收入",hits=[dict(value=None)])
        self.assertEqual(reports.extract(result,chat)["mode"],"abstain")
        result["hits"][0]["value"]="22,233 千元"
        self.assertEqual(reports.extract(result,chat)["mode"],"table")
        chat.assert_not_called()

    def test_quotes(self):
        passage="研发投入占营业收入比例 5.14% 4.58% 4.72%"
        result=dict(label=None,key=KEY,question="研发投入占比",hits=[dict(content=passage)])
        for n,s,expected in [(1,passage,"quote"),(1,passage+" 元","abstain"),(1,passage[:13],"abstain"),
                             (1,"研发投入占营业收入比例 6%","abstain"),(0,passage,"abstain"),
                             (True,passage,"abstain"),(3,passage,"abstain"),(1,None,"abstain")]:
            with self.subTest(n=n,s=s):
                chat=Mock(return_value={"content":json.dumps({"evidence":n,"quote":s})})
                self.assertEqual(reports.extract(result,chat)["mode"],expected)
        for chat in [Mock(side_effect=TimeoutError),Mock(return_value={"content":"oops"})]:
            self.assertEqual(reports.extract(result,chat)["mode"],"offline")
        result["question"]="明年股价预测"
        self.assertEqual(reports.extract(result,None)["mode"],"abstain")

    def test_correct_only_unique_citation(self):
        phrase="公司主要从事电池的研发、生产和销售。"
        actual=dict(content=phrase.replace("电池","电\n池"))
        result=dict(label=None,key=KEY,question="主营业务有哪些？",
                    hits=[dict(content="这是另一段话"),actual])
        chat=Mock(return_value={"content":json.dumps({"evidence":1,"quote":phrase})})
        answer=reports.extract(result,chat)
        self.assertTrue(answer["realigned"])
        self.assertEqual(answer["evidence"],2)
        result["hits"].append(actual)
        self.assertEqual(reports.extract(result,chat)["mode"],"abstain")

    def test_split(self):
        source="甲"*300+"。"+"乙"*501
        parts=list(reports.split(source))
        self.assertTrue(all(len(c)<=360 for c in parts))
        self.assertEqual(parts[0][-1],"。")
        self.assertEqual(source,parts[0]+"".join(c[72:] for c in parts[1:]))

    def test_api(self):
        origin="http://127.0.0.1:8770"
        with tempfile.TemporaryDirectory() as tmp,patch.object(reports,"INDEX",Path(tmp)/"absent.db"):
            stocks=research.load(research.generate(Path(tmp)/"demo.db"))
            with TestClient(research.create_app(stocks,Path(tmp)/"runs.db",True),base_url=origin) as client:
                self.assertEqual(client.get("/reports").status_code,200)
                self.assertEqual(client.get("/reports/catalog").json(),[])
                self.assertEqual(client.get("/reports/pdf/unlisted").status_code,400)
                path="/reports/search"
                body={"key":KEY,"q":"营收"}
                self.assertEqual(client.post(path,json=body).status_code,403)
                client.headers["Origin"]=origin
                for req in [body,{},dict(body,generate="false"),dict(body,q="比亚迪")]:
                    self.assertEqual(client.post(path,json=req).status_code,400)
                with patch.object(reports,"retrieve",return_value=dict(hits=[])),patch.object(research,"chat") as chat:
                    self.assertIsNone(client.post(path,json=dict(body,generate=False)).json()["answer"])
                    chat.assert_not_called()


if __name__=="__main__":
    unittest.main()
