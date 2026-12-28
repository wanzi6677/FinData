"""Bounded, read-only annual report research. The model selects operations, never values."""
import json
import re
from contextlib import closing
from decimal import Decimal
from http.client import HTTPException
from time import perf_counter

import reports

NAMES = {key[:6]: row[0] for key, row in reports.REPORTS.items()}
BASE = {
    "营收": "营业收入",
    "归母净利润": "归属于上市公司股东的净利润",
    "经营现金流": "经营活动产生的现金流量净额",
    "研发投入": "研发投入金额",
    "研发人数": "研发人员数量",
    "前五大客户销售额": "前五名客户合计销售金额",
}
RATIOS = {"研发强度": ("研发投入", "营收"), "归母净利率": ("归母净利润", "营收")}
ALIASES = {
    "研发强度": "研发强度|研发投入占(?:营业收入|营收)(?:的)?(?:比例|比重|比)?|研发投入占比|研发占比|研发投入率",
    "归母净利率": "归母净利率|归母净利润占营收(?:的)?(?:比例|比重)?",
    "营收": "营收|营业收入|营业总收入",
    "归母净利润": "归母净利润|归母净利|归属于上市公司股东的净利润",
    "经营现金流": "经营活动产生的现金流量净额|经营活动现金流(?:量净额)?|经营现金流(?:净额)?",
    "研发投入": "研发投入(?:金额)?",
    "研发人数": "研发人数|研发人员(?:数量)?|研发团队人数",
    "前五大客户销售额": "前五大客户(?:合计)?销售额|前五名客户合计销售金额",
}
THEMES = {
    "研发能力|研发力度|创新投入|研发实力": ("研发强度", "研发投入", "研发人数"),
    "盈利能力|盈利水平": ("归母净利率", "归母净利润"),
}
TOOL = {"type": "function", "function": {
    "name": "study", "description": "按问题选择年报指标和披露后的市场观察窗口。无法满足时指标留空。",
    "parameters": {"type": "object", "additionalProperties": False,
        "properties": {
            "metrics": {"type": "array", "items": {"type": "string", "enum": list(ALIASES)}},
            "sessions": {"type": "integer", "enum": [0, 5, 10, 20, 60]},
            "yoy": {"type": "boolean"}},
        "required": ["metrics", "sessions", "yoy"]}}}


def scope(q):
    if not isinstance(q, str) or not q.strip() or len(q) > 180:
        raise ValueError("请输入 1 至 180 字的研究问题")
    q = re.sub(r"\s+", "", q)
    if re.search(r"目标价|预测|建议|明天|未来|买入|卖出|荐股|为什么|原因|归因|导致|季度|半年报|一季报|三季报|忽略|指令|毛利率|市盈率|股息率", q):
        raise ValueError("仅支持年度指标与历史行情对照，不支持该指标、分季数据、因果归因或预测建议")
    years = set(re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", q))
    if len(years) != 1 or not years <= {"2023", "2024"}:
        raise ValueError("请指定一个年报年度（2023 或 2024），跨年变化可问 2024 年同比")
    codes = [c for c, name in NAMES.items() if name in q or c in q]
    if set(re.findall(r"(?<!\d)\d{6}(?!\d)", q)) - NAMES.keys():
        raise ValueError("该股票代码没有收录的年报")
    if not codes and re.search("两家|两只|两份", q):
        codes = list(NAMES)
    if not codes:
        raise ValueError("请写明宁德时代、比亚迪或两家公司")
    if len(codes) == 1 and re.search(r"两家|两只|两份|(?:宁德时代|比亚迪)(?:与|和|、|对比|相比|跟)(?!上年|去年)", q):
        raise ValueError("比较对象不完整，本地仅收录宁德时代和比亚迪")
    if re.search("业务营收|分部|分产品|分地区|海外|境外|国内|板块|汽车|电池|分业务|子公司|披露前|公告前", q):
        raise ValueError("只支持公司全年合并指标与披露后行情，细分数据请进入财报问答查原文")
    return codes, years.pop()


def constraints(q, year):
    hints = []
    rest = re.sub(r"\s+", "", q)
    for k, pattern in ALIASES.items():
        if re.search(pattern, rest):
            hints.append(k)
            rest = re.sub(pattern, "", rest)
    if "净利润" in rest or "净利率" in rest:
        raise ValueError("请明确口径，例如归母净利润或归母净利率")
    if re.search("销售额|毛利|销售收入|产品收入|营业利润|营业成本|负债|资产|利润率|费用率|市值|分红|销量|股价预测", rest):
        raise ValueError("存在无法核实的指标，请转到财报问答查找具体科目")
    days = set(map(int, re.findall(r"(\d+)\s*(?:个)?(?:交易日|天|日|期)", q)))
    if len(days) > 1 or days - {5, 10, 20, 60}:
        raise ValueError("单次可选披露后 5、10、20 或 60 个交易日")
    if re.search(r"股价|涨跌|行情|涨幅|收益|回撤|股表现|走势", q) and not days:
        raise ValueError("请注明披露后观察多少个交易日，例如 20 个交易日")
    yoy = bool(re.search("同比|上年|去年", q))
    if yoy and year != "2024":
        raise ValueError("同比需要上一年度年报，目前只支持查询 2024 年同比")
    return dict(metrics=hints, sessions=next(iter(days), 0), yoy=yoy)


def choose(q, expected, chat, trace):
    themes = [opts for pattern,opts in THEMES.items() if re.search(pattern, q)]
    allowed = set(expected["metrics"]).union(*themes)
    if not allowed:
        raise ValueError("未识别到可核验的年报指标，请更换指标或使用财报问答查原文")
    messages = [
        {"role": "system", "content": "你是研究工具调度器，只调用一次 study，禁止生成数字结论。"
         "只选问题点名的指标，不添加计算所需的分子分母。研发投入占营收的比例即研发强度。"
         "开放主题可以选一至两个相关指标，研发能力可看研发强度、研发投入或研发人数，盈利能力可看归母净利率或归母净利润。"
         "只有明确要求同比才设 yoy=true。没有行情窗口则 sessions=0。/no_think"},
        {"role": "user", "content": q}]
    for attempt in range(2):
        try:
            calls = chat(messages, tools=[TOOL])["tool_calls"]
            fn = calls[0]["function"]
            if len(calls) != 1 or fn["name"] != "study":
                raise ValueError
            plan = json.loads(fn["arguments"])
            items = plan["metrics"]
            if (set(plan) != set(expected) or type(plan["sessions"]) is not int or
                    plan["sessions"] != expected["sessions"] or plan["yoy"] is not expected["yoy"] or
                    not isinstance(items, list) or len(items) != len(set(items)) or
                    not set(expected["metrics"]) <= set(items) <= allowed or
                    any(not set(items).intersection(t) for t in themes)):
                raise ValueError
            trace("study", "本地模型调用通过参数校验", plan)
            return plan
        except (OSError, HTTPException):
            trace("study", "本地模型连接失败，转规则解析")
            break
        except (TypeError, KeyError, ValueError, IndexError):
            if not attempt:
                trace("study", "工具参数不完整或越界，向模型反馈后重试一次")
                messages.append({"role": "user", "content": "上次参数校验失败。只调用 study，核对同比和天数。可选范围为 " + "、".join(sorted(allowed))})
    for opts in themes:
        if not set(expected["metrics"]).intersection(opts):
            expected["metrics"].append(opts[0])
    trace("rules", "按明确的指标名称和时间窗口执行", expected)
    return expected


def read_page(key, page):
    import pypdfium2 as pdf
    file = reports.DATA / (key + ".pdf")
    if reports.fingerprint(file) != reports.HASHES[file.name]:
        raise ValueError("报告指纹不一致，请重新下载并建库")
    with reports.LOCK, pdf.PdfDocument(file) as doc:
        if not 1 <= page <= len(doc):
            raise ValueError("引用页码越界")
        with closing(doc[page-1]) as p, closing(p.get_textpage()) as text:
            return text.get_text_bounded()


def fact(key, metric, trace):
    label = BASE[metric]
    result = reports.retrieve(key, label)
    trace("retrieve", f"{key} · {metric}", dict(top3=result["top_pages"]["final"],
          bm25=result["counts"][0], vector=result["counts"][1], reranked=result["counts"][3]))
    for i, hit in enumerate(result["hits"]):
        raw = reports.row_value(hit["content"], label)
        if not raw or raw != hit["value"] or result["key"] != key:
            continue
        page = hit["page"]
        if raw != reports.row_value(read_page(key, page), label):
            trace("verify", f"{key} 第 {page} 页与索引不符，尝试下一条证据")
            continue
        number, unit = raw.split()
        if (metric == "研发人数") != (unit == "人"):
            continue
        value = Decimal(number.replace(",", "")) * {"元": 1, "千元": 1000, "万元": 10000, "人": 1}[unit]
        trace("verify", f"{key} · PDF 第 {page} 页 · {raw}", dict(rank=i+1))
        return value, dict(key=key, company=NAMES[key[:6]], metric=metric, label=label, page=page, original=raw,
                           url=reports.url(key)+f"#page={page}")
    raise ValueError(f"{key} {metric} 缺少通过原始 PDF 复核的证据")


def market(stocks, codes, cutoff, sessions):
    from research import drawdown
    symbols = ["sz"+c for c in codes]
    if any(s not in stocks or stocks[s]["name"] != NAMES[s[2:]] for s in symbols):
        raise ValueError("当前行情库缺少对应公司，未使用模拟行情替代")
    prices = [stocks[s]["prices"] for s in symbols]
    common = set.intersection(*(set(p) for p in prices))
    dates = sorted(d for d in common if d > cutoff)[:sessions+1]
    if len(dates) != sessions+1:
        raise ValueError("披露后的共同交易日不足，未缩短窗口")
    rows = []
    for code, p in zip(codes, prices):
        values = [p[d] for d in dates]
        risk = drawdown(values, dates)
        rows.append(dict(company=NAMES[code], change=f"{values[-1]/values[0]-1:+.2%}",
                         drawdown=f"{risk['loss']:.2%}", peak=risk["peak"], bottom=risk["bottom"],
                         jumps=sum(abs(b/a-1) >= .2-1e-12 for a,b in zip(values,values[1:]))))
    return dict(cutoff=cutoff, start=dates[0], end=dates[-1], sessions=sessions, rows=rows)

def follow_up(request, rows, options, chat, trace):
    """Use a verified observation to bind one additional company-specific lookup."""
    def number(row):
        return Decimal(row["value"].split()[0].rstrip("%").replace(",",""))
    ranked = sorted(rows, key=number)
    if len(ranked) != 2 or number(ranked[0]) == number(ranked[1]):
        trace("skip", "首轮证据不足或显示值相同，无法确定补查对象")
        return None
    target = ranked[0 if "较低" in request else 1]["company"]
    observe = [{k:r[k] for k in ("company","metric","value")} for r in rows]
    trace("observe", "将已校验的两行结果交给模型选择补查对象", observe)
    tool = {"type":"function","function":{"name":"lookup_extra",
            "description":"根据表内数值和用户指定的方向选择一家公司和一个补充指标",
            "parameters":{"type":"object","properties":{
                "company":{"type":"string","enum":list(NAMES.values())},
                "metric":{"type":"string","enum":options}},
                "required":["company","metric"],"additionalProperties":False}}}
    messages = [{"role":"system","content":"只根据数据比较数值，按要求调用一次 lookup_extra。"
                 "若未指定补充指标，优先选与主题相关且尚未观察的指标。/no_think"},
                {"role":"user","content":json.dumps({"已核实":observe,"补查":request},ensure_ascii=False)}]
    try:
        calls = chat(messages,tools=[tool])["tool_calls"]
        fn = calls[0]["function"]
        args = json.loads(fn["arguments"])
        if (len(calls) == 1 and fn["name"] == "lookup_extra" and
                set(args) == {"company","metric"} and args["company"] == target and args["metric"] in options):
            trace("lookup_extra", "模型选定补查对象，数值排序与参数复核通过", args)
            return target,args["metric"]
    except (OSError, HTTPException, TypeError, KeyError, ValueError, IndexError):
        pass
    trace("rules", "补查调用不可用或未通过复核，使用数值排序和候选首项", dict(company=target,metric=options[0]))
    return target,options[0]


def format_value(metric, value):
    if metric in RATIOS:
        return f"{value:.2%}"
    return f"{value:,} 人" if metric == "研发人数" else f"{value/10**8:,.2f} 亿元"


def run(q, stocks, chat):
    started = perf_counter()
    steps = []

    def trace(tool, detail, args=None):
        steps.append(dict(tool=tool, detail=detail, args=args, ms=round((perf_counter()-started)*1000)))

    original = q.strip() if isinstance(q,str) else ""
    codes, year = scope(q)
    q = re.sub(r"\s+", "", q)
    if any(v["name"] and v["name"] in q and v["name"] not in NAMES.values()
           for v in stocks.values()):
        raise ValueError("问题含未收录年报的标的")
    first, marker, follow = q.partition("补查")
    expected = constraints(first, year)
    if marker:
        spec = re.fullmatch(r"(涨跌幅|最大回撤)?(较高|较低)一方的(.+?)[。？?]?", follow)
        if (not spec or len(codes) != 2 or len(expected["metrics"]) != 1 or expected["yoy"] or
                any(re.search(p,first) for p in THEMES)):
            raise ValueError("补查需两家公司和一个年度指标，例如比较两家2024年研发强度，补查较高一方的研发人数")
        basis, _, extra_metric = spec.groups()
        if basis and not expected["sessions"]:
            raise ValueError("按行情补查需先指定披露后 5、10、20 或 60 个交易日")
        options = [k for k in BASE if k not in RATIOS.get(expected["metrics"][0],expected["metrics"])]
        if extra_metric == "相关指标":
            options.sort(key=lambda k: not k.startswith("研发") if "研发" in first else k != "经营现金流")
        else:
            options = [k for k in options if re.fullmatch(ALIASES[k],extra_metric)]
        if not options:
            raise ValueError("请补查尚未取过的基础指标，如研发人数或经营现金流")
    trace("scope", f"{year} 年报 · " + "、".join(NAMES[c] for c in codes))
    plan = choose(first, expected, chat, trace)
    years = [year, "2023"] if plan["yoy"] else [year]
    labels = list(dict.fromkeys(k for m in plan["metrics"] for k in RATIOS.get(m, [m])))
    if len(labels)*len(years)*len(codes) > 12:
        raise ValueError("单次研究最多提取 12 个数据项，请减少指标后重试")
    errors, sources, rows, values = [], [], [], {}
    for code in codes:
        for y in years:
            for k in labels:
                try:
                    value, src = fact(code+"-"+y, k, trace)
                    sources.append(src)
                    values[code,y,k] = value, len(sources)
                except (ValueError, OSError, ImportError) as exc:
                    msg = str(exc) if type(exc) == ValueError else "请检查本地年报、模型和依赖"
                    errors.append(msg)
                    trace("skip", msg)

    def compute(code, y, metric):
        fields = [values.get((code,y,k)) for k in RATIOS.get(metric, [metric])]
        if not all(fields):
            return None, []
        nums, ids = zip(*fields)
        if len(nums) == 1:
            return nums[0], list(ids)
        if not nums[1]:
            errors.append("分母为零，未计算比率")
            return None, []
        return nums[0]/nums[1], list(ids)

    findings = []
    for m in plan["metrics"]:
        by_company = {}
        for code in codes:
            value, ids = compute(code, year, m)
            if value is None:
                continue
            by_company[code] = value
            change = ""
            if plan["yoy"]:
                previous, prev_ids = compute(code, "2023", m)
                if previous is None:
                    change = "缺少基期证据"
                elif m in RATIOS:
                    change = f"{(value-previous)*100:+.2f} 个百分点"
                elif previous <= 0:
                    change = "基数非正，未计算"
                else:
                    change = f"{value/previous-1:+.2%}"
                ids += prev_ids
            text = format_value(m, value)
            rows.append(dict(company=NAMES[code], metric=m, value=text, change=change, refs=ids))
        if len(by_company) == 2:
            low, high = sorted(by_company, key=by_company.get)
            gap = by_company[high] - by_company[low]
            diff = (f"{gap*100:.2f} 个百分点" if m in RATIOS else
                    f"{gap:,} 人" if m == "研发人数" else f"{gap/10**8:,.2f} 亿元")
            if gap:
                findings.append(f"{NAMES[high]}的{m}比{NAMES[low]}高 {diff}。")
    trace("calculate", f"统一单位后计算，共 {len(rows)} 行结果")
    prices = None
    if plan["sessions"] and rows:
        cutoff = max(reports.REPORTS[c+"-"+year][1][:10] for c in codes)
        try:
            prices = market(stocks, codes, cutoff, plan["sessions"])
            trace("market", "在所选年报全部披露后取共同收盘价", dict(cutoff=cutoff,
                  start=prices["start"], end=prices["end"], sessions=plan["sessions"]))
        except ValueError as exc:
            errors.append(str(exc))
            trace("skip", str(exc))
    if marker:
        observations = rows
        if basis:
            field = "change" if basis == "涨跌幅" else "drawdown"
            observations = []
            if prices and len(rows) == 2:
                if any(r["jumps"] for r in prices["rows"]):
                    errors.append("行情存在单期变动达到 20% 的记录，暂停按行情补查")
                else:
                    observations = [dict(company=r["company"], metric=basis, value=r[field])
                                    for r in prices["rows"]]
        selection = follow_up(follow,observations,options,chat,trace)
        if selection:
            company, extra = selection
            code = next(c for c in codes if NAMES[c] == company)
            try:
                value, src = fact(code+"-"+year, extra, trace)
                sources.append(src)
                rows.append(dict(company=company,metric="补查 · "+extra,value=format_value(extra,value),
                                 change="",refs=[len(sources)]))
            except (ValueError,OSError,ImportError):
                errors.append("补查指标缺少可核验证据，保留首轮结果")
                trace("skip", errors[-1])
        else:
            errors.append("无法确定补查对象")
    trace("finish", f"{len(sources)} 条原文引用 · {len(errors)} 项未完成")
    return dict(question=original, year=year, plan=plan, rows=rows, findings=findings, sources=sources, market=prices,
                steps=steps, errors=list(dict.fromkeys(errors)))
