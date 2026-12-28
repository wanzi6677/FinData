"""New question phrasing on the same four filings. No private price data is needed."""
import argparse
import json
from pathlib import Path
import annual_agent
import reports
from research import chat

# question, scope for single-report baseline, target (report, PDF page) pairs, expected output.
CASES = [
    ("请核算宁德时代2023年全年的归母净利率", "300750-2023", [7], "11.01%"),
    ("比亚迪在2024年的研发投入占营收的比例是多少", "002594-2024", [10,34], "6.97%"),
    ("按比亚迪2023年年报口径计算归母净利率", "002594-2023", [11], "4.99%"),
    ("宁德时代在2024年报披露的研发投入率有多高", "300750-2024", [9,25], "5.14%"),
    ("按年报看比亚迪2024年的归母净利率", "002594-2024", [10,11], "5.18%"),
    ("能给出2023年宁德时代的研发强度吗", "300750-2023", [7,22], "4.58%"),
    ("2024年比亚迪的研发人员总数达到了多少人", "002594-2024", [33], "121,598 人"),
    ("想查宁德时代2023年年报中的研发团队人数", "300750-2023", [22], "20,604 人"),
    ("宁德时代2024年整体营业收入同比变动幅度", "300750-2024", [9,7], "-9.70%"),
    ("比亚迪2024年经营现金流相较去年变化多少", "002594-2024", [11,11], "-21.37%"),
    ("宁德时代2024年研发投入与上年相比增长多少", "300750-2024", [25,22], "+1.37%"),
    ("查看比亚迪2024年归母净利润同比增减情况", "002594-2024", [11,11], "+34.00%"),
]


def offline(*args, **kwargs):
    raise ConnectionError


def evidence_at_3(wanted, base, stage):
    # A page number is only unique within its filing. Duplicate chunks count once.
    missing = sorted((k,p) for k,p in wanted if p not in base[k][stage][:3])
    return {"recall": 1 - len(missing)/len(wanted), "missing": missing}


def evaluate(model, report=None):
    bm25 = rag = cited = correct = calls = 0
    cases = []
    for q, key, pages, expected in CASES:
        yoy = any(t in q for t in ("同比", "上年", "去年"))
        keys = [key, key[:7]+"2023"] if yoy else [key]*len(pages)
        wanted = set(zip(keys,pages,strict=True))
        # For comparison, give each baseline the same document scope, including both years.
        base = {k:reports.retrieve(k,q.replace(key[-4:], ""))["top_pages"] for k in set(keys)}
        evidence = {s:evidence_at_3(wanted,base,s) for s in ("bm25","final")}
        hits = {s:not score["missing"] for s,score in evidence.items()}
        bm25 += hits["bm25"]
        rag += hits["final"]
        result = annual_agent.run(q,{},model)
        calls += int(any(s["detail"]=="本地模型调用通过参数校验" for s in result["steps"]))
        refs = {(s["key"], s["page"]) for s in result["sources"]}
        cited += wanted == refs
        field = "change" if yoy else "value"
        passed = (wanted == refs and not result["errors"] and len(result["rows"]) == 1 and
                  result["rows"][0][field] == expected)
        correct += passed
        cases.append(dict(question=q, target=sorted(wanted), baseline=evidence,
                          expected=expected, actual=result["rows"], cited=sorted(refs),
                          passed=passed, errors=result["errors"], trace=result["steps"]))
        print(q, hits, "cited", wanted == refs, "value+refs", passed,flush=True)
    print("total",len(CASES),"BM25",bm25,"RAG",rag,"agent refs",cited,
          "agent value+refs",correct,"validated model plans",calls)
    recall = {s:sum(c["baseline"][s]["recall"] for c in cases)/len(cases)
              for s in ("bm25","final")}
    print("mean page Recall@3 (3 chunks per filing)", recall)
    if report:
        report.write_text(json.dumps(dict(mean_recall_at_3=recall, validated_plans=calls,
                                          cases=cases), ensure_ascii=False, indent=2), encoding="utf-8")
    if correct < len(CASES):
        raise SystemExit("Check failed cases above")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--model",action="store_true",help="Try local LM Studio before rules")
    parser.add_argument("--report", type=Path, help="Save per-question page misses, values and trace as JSON")
    args=parser.parse_args()
    evaluate(chat if args.model else offline, args.report)
