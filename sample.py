"""Deterministic synthetic trading days for a data-free checkout."""
from datetime import date,timedelta
from math import sin
import sqlite3
from contextlib import closing


def generate(path):
    path.parent.mkdir(exist_ok=True)
    if path.exists():
        return path
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
        CREATE TABLE stocks(symbol PRIMARY KEY,name,industry);
        CREATE TABLE prices(symbol,date,open,high,low,close,volume,PRIMARY KEY(symbol,date));
        """)
        for i in range(4):
            symbol=f"xx{i+1:06}"
            db.execute("INSERT INTO stocks VALUES(?,?,?)",(symbol,"模拟标的"+str(i+1),["甲组","乙组"][i%2]))
            prev=20+i
            for j in range(365):
                day=date(2025,1,1)+timedelta(days=j)
                if day.weekday()>4 or (i==2 and j==7):
                    continue
                price=round(20+i+j*.01+3*sin(j/(10+i*3))+sin(j*.37+i),2)
                db.execute("INSERT INTO prices VALUES(?,?,?,?,?,?,?)",
                           (symbol,day.isoformat(),prev,max(prev,price)+.2,min(prev,price)-.2,price,50000+j))
                prev=price
    return path
