import sqlite3
from pathlib import Path
import pandas as pd
from engine import bounds
DB=Path(__file__).with_name('levels.sqlite3')
def fixed_levels(symbol, bars, vol, db=DB):
    bars=bars.sort_index(); dates=pd.DatetimeIndex(bars.index).tz_localize(None).normalize()
    last=dates[-1]; out=[]
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS anchors (symbol TEXT, horizon TEXT, period TEXT, anchor REAL, iv REAL, days REAL, iv_date TEXT, PRIMARY KEY(symbol,horizon,period))')
        for label,freq in [('Daily','D'),('Weekly','W-SUN'),('Monthly','M')]:
            p=last.to_period(freq); key=str(p); mask=dates.to_period(freq)==p
            start=p.start_time; end=p.end_time.normalize(); days=(end-start).days+1
            row=conn.execute('SELECT anchor,iv,days,iv_date FROM anchors WHERE symbol=? AND horizon=? AND period=?',(symbol,label,key)).fetchone()
            if row is None:
                prior=vol[vol.index<start].dropna(); first=bars.loc[mask].iloc[0]
                if prior.empty or not (first.Open>0 and prior.iloc[-1]>0): continue
                row=(float(first.Open),float(prior.iloc[-1])/100,days,str(prior.index[-1].date()))
                conn.execute('INSERT OR IGNORE INTO anchors VALUES (?,?,?,?,?,?,?)',(symbol,label,key,*row))
                row=conn.execute('SELECT anchor,iv,days,iv_date FROM anchors WHERE symbol=? AND horizon=? AND period=?',(symbol,label,key)).fetchone()
            f,v,d,vd=row
            for z in [.5,1,1.5,2,3]:
                lo,hi=bounds(f,v,d/365,z); out.append(dict(Horizon=label,Period=key,Anchor=f,IV_pct=v*100,IV_date=vd,Sigma=z,Lower=lo,Upper=hi))
    return pd.DataFrame(out)
def archive(db=DB):
    with sqlite3.connect(db) as c:
        return pd.read_sql_query('SELECT * FROM anchors ORDER BY period DESC',c)
