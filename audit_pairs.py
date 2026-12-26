"""Cross-check the active dataset without printing or exporting prices."""
from itertools import combinations
from math import isclose, prod
from research import ROOT, compare, load, generate


def audit(stocks):
    total = 0
    for a,b in combinations(stocks,2):
        left,right = (compare(stocks,x,y,"0001-01-01","9999-12-31") for x,y in ((a,b),(b,a)))
        for key in ("returns","vol","risks","excluded","series","sensitivity"):
            if left[key] != right[key][::-1]:
                raise AssertionError((a,b,key))
        if left["days"]!=right["days"] or left["wins"]+right["wins"]>left["windows"]:
            raise AssertionError((a,b,"alignment"))
        for k,prices in enumerate(left["series"]):
            monthly = prod(1+m["ret"][k] for m in left["months"])-1
            if not isclose(monthly,left["returns"][k],abs_tol=1e-10,rel_tol=1e-10):
                raise AssertionError((a,b,"months"))
            # Independent check scanning future minima rather than past peaks.
            low = prices[-1]
            loss = 0
            for price in reversed(prices):
                low = min(price,low)
                loss = max(loss,1-low/price)
            if not isclose(loss,left["risks"][k]["loss"],abs_tol=1e-12):
                raise AssertionError((a,b,"drawdown"))
        total += 1
    return total


if __name__=="__main__":
    cfg=ROOT/".local-path"
    db=ROOT/cfg.read_text("utf-8-sig").strip() if cfg.exists() else generate(ROOT/".demo"/"sample.db")
    print("PASS: symmetry, compounding, reverse drawdown check across",audit(load(db)),"pairs")
