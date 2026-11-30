import pandas as pd
import numpy as np
def shifted_strikes(strikes,basis):
    return np.asarray(strikes)-basis
def aligned_basis(f,c):
    def series(d):
        s=d.Close.dropna().copy()
        if s.index.tz is None: raise ValueError('Intraday timestamps must be timezone aware')
        s.index=s.index.tz_convert('UTC'); return s
    x=pd.concat([series(f).rename('f'),series(c).rename('c')],axis=1,join='inner').dropna().sort_index()
    if x.empty: raise ValueError('No common bar timestamps')
    r=x.iloc[-1]; return float(r.f-r.c),x.index[-1],float(r.f),float(r.c)
def manual_bars(file):
    d=pd.read_csv(file); d.index=pd.to_datetime(d.pop('date'),format='%Y-%m-%d'); d['Open']=pd.to_numeric(d['Open'],errors='raise')
    if d.empty or d.index.has_duplicates or not (np.isfinite(d.Open)&(d.Open>0)).all(): raise ValueError('Invalid daily opens')
    return d.sort_index()
