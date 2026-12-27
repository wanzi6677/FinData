"""Small, fixed regression set. Reference pages are 1-based PDF pages, not printed folios."""
import reports

QUESTIONS = [
    "年度营收是多少？", "归母净利润是多少？", "经营现金流净额是多少？",
    "有多少研发人员？", "前五大客户合计销售额是多少？", "研发投入是多少？",
    "研发投入占营业收入比例是多少？", "员工数量、专业构成和教育程度如何？",
    "控股股东情况如何？", "董事会秘书和证券事务代表的联系方式是什么？",
]
# Page annotations for ten prompts and original first-column values for the first six.
GOLD = {
    "300750-2024": ([9,9,9,24,23,25,25,57,100,8],
        ["362,012,554 千元","50,744,682 千元","96,990,345 千元","20,346 人","134,064,232 千元","18,606,756 千元"]),
    "300750-2023": ([7,7,7,22,21,22,22,57,101,6],
        ["40,091,704.49 万元","4,412,124.83 万元","9,282,612.44 万元","20,604 人","14,745,899.95 万元","1,835,610.84 万元"]),
    "002594-2024": ([10,11,11,33,26,34,34,66,129,9],
        ["777,102,455,000.00 元","40,254,346,000.00 元","133,453,873,000.00 元","121,598 人","142,613,553,000.00 元","54,160,964,000.00 元"]),
    "002594-2023": ([11,11,11,27,21,27,27,63,128,9],
        ["602,315,354,000.00 元","30,040,811,000.00 元","169,725,025,000.00 元","102,844 人","104,482,886,000.00 元","39,917,743,000.00 元"]),
}


def evaluate():
    results={}
    errors=[]
    for key,(pages,values) in GOLD.items():
        for i,(question,page) in enumerate(zip(QUESTIONS,pages,strict=True)):
            result=reports.retrieve(key,question)
            for stage,top in result["top_pages"].items():
                rank=1+top.index(page) if page in top else 0
                results.setdefault(stage,[]).append(rank)
            if page not in result["top_pages"]["final"]:
                print("final miss",key,question,page,result["top_pages"]["final"])
            first=result["hits"][0]
            if i<len(values) and (first["page"]!=page or first["value"]!=values[i]):
                errors.append((key,question,first["value"],values[i]))
        print("checked",key,flush=True)
    print("stage  hit@1  hit@3  MRR@3")
    for stage,ranks in results.items():
        print(stage,ranks.count(1),sum(bool(x) for x in ranks),
              round(sum(1/x for x in ranks if x)/len(ranks),4))
    total=sum(len(values) for _,values in GOLD.values())
    print("first value + unit + page",total-len(errors),"/",total,errors)
    if errors or sum(bool(x) for x in results["final"])<39:
        raise SystemExit("Regression in table values or final page Hit@3")


if __name__=="__main__":
    evaluate()
