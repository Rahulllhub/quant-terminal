import streamlit as st
import pandas as pd
import numpy as np
import yfinance as yf
from datetime import datetime, timezone, timedelta
from engine import probability,bounds,gamma
from levels import fixed_levels,archive
from cfd import aligned_basis, shifted_strikes, manual_bars
st.set_page_config(page_title='GC / NQ Quant Terminal v2.1',layout='wide')
st.title('Gold / Nasdaq Quant Terminal v2.1')
st.caption('Research only · delayed feeds · risk-neutral probabilities')
@st.cache_data(ttl=840)
def bars(symbol,period='2y',interval='1d'):
    d=yf.Ticker(symbol).history(period=period,interval=interval,auto_adjust=False,timeout=12)
    if d.empty: raise ValueError('No data: '+symbol)
    return d.sort_index()
def history(symbol,period='2y'):
    s=bars(symbol,period)['Close'].dropna().copy(); s.index=pd.DatetimeIndex(s.index).tz_localize(None).normalize(); return s
@st.cache_data(ttl=840)
def treasury():
    import urllib.request,io
    with urllib.request.urlopen('https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS3MO',timeout=12) as response:
        d=pd.read_csv(io.BytesIO(response.read()))
    s=pd.to_numeric(d.iloc[:,1],errors='coerce').dropna(); i=s.index[-1]; return float(s.loc[i]),str(d.iloc[i,0])
asset=st.sidebar.radio('Instrument',['Gold','Nasdaq'])
symbol,volsym,mult,step=('GC=F','^GVZ',100,25) if asset=='Gold' else ('NQ=F','^VXN',20,100)
proxy=st.sidebar.text_input('Free CFD proxy (not broker feed)', 'XAUUSD=X' if asset=='Gold' else '^NDX',key=asset+'proxy')
manual=st.sidebar.file_uploader('Broker daily OHLC CSV (optional)',type='csv',key=asset+'ohlc')
auto=st.sidebar.checkbox('Auto refresh every 15 minutes',True)
@st.fragment(run_every='15m' if auto else None)
def dashboard():
    if st.button('Refresh now'): st.cache_data.clear()
    now=pd.Timestamp.now(tz='UTC'); st.caption('Last refresh attempt: '+str(now))
    try:
        daily=bars(symbol); vs=history(volsym); iv=float(vs.iloc[-1])/100
        st.caption(f'Volatility proxy {volsym}: {iv:.2%}, observation {vs.index[-1].date()}')
        if (now.date()-vs.index[-1].date()).days>4: st.warning('Volatility observation is old.')
    except Exception as e: st.error(str(e)); return
    try:
        intra=bars(symbol,'5d','15m'); f=float(intra.Close.dropna().iloc[-1]); ts=intra.Close.dropna().index[-1]; st.caption(f'Futures 15-minute bar: {ts}')
        if now-pd.Timestamp(ts).tz_convert('UTC')>pd.Timedelta(minutes=45): st.warning('Futures quote older than 45 minutes; market may be closed.')
    except Exception as e:
        f=float(daily.Close.iloc[-1]); st.warning(f'Intraday unavailable; daily bar fallback {daily.index[-1]}: {e}')
    try:
        rate,rd=treasury(); r=rate/100; st.caption(f'FRED 3-month Treasury: {rate:.2f}% ({rd})')
        if (now.date()-pd.Timestamp(rd).date()).days>7: st.warning('Treasury rate is old.')
    except Exception:
        r=st.number_input('Treasury unavailable: manual rate %',value=4.)/100
    st.metric('Futures reference',f'{f:,.2f}')
    cb=None; basis=None
    try:
        cb=manual_bars(manual) if manual else bars(proxy)
        st.caption('CFD anchor source: '+('uploaded broker opens' if manual else proxy+' (proxy, not broker)')+' · '+str(cb.index[-1]))
    except Exception as e: st.warning('CFD daily data unavailable: '+str(e))
    mode=st.radio('Basis source',['Matched proxy bars','Manual synchronized quotes','Disabled'],horizontal=True)
    if mode=='Matched proxy bars':
        try:
            basis,ts,fp,cp=aligned_basis(bars(symbol,'5d','15m'),bars(proxy,'5d','15m'))
            st.caption(f'Matched 15m bar {ts}: futures {fp:.2f}, proxy {cp:.2f}')
            if now-ts>pd.Timedelta(minutes=45): st.warning('Matched basis is stale; conversion is indicative only.')
        except Exception as e: st.warning('No matched basis: '+str(e))
    elif mode=='Manual synchronized quotes':
        mf=st.number_input('Matching futures quote',min_value=0.,value=0.)
        mc=st.number_input('Broker CFD quote at same instant',min_value=0.,value=0.)
        stamp=st.text_input('Quote timestamp (UTC ISO format)')
        if mf and mc and stamp:
            try:
                ts=pd.to_datetime(stamp,utc=True); basis=mf-mc
                if abs(now-ts)>pd.Timedelta(minutes=15): st.warning('Manual basis timestamp is not recent.')
            except Exception: st.warning('Invalid timestamp')
    if basis is not None: st.metric('Futures minus CFD basis',f'{basis:+.2f}')
    a,b,c,d=st.tabs(['Probability & ranges','Options & gamma','Macro','Backtest'])
    with a:
        levels=fixed_levels(symbol,daily,vs)
        st.caption('Futures fixed levels (Yahoo trading dates).')
        st.dataframe(levels.round(3),hide_index=True)
        if cb is not None:
            # Uploaded broker anchors are session-local, not shared across visitors.
            import tempfile
            if manual:
                with tempfile.TemporaryDirectory() as tmp:
                    native=fixed_levels('broker:'+asset,cb,vs,db=tmp+'/anchors.db')
            else:
                native=fixed_levels('CFD:'+proxy,cb,vs)
            st.subheader('Native CFD / proxy fixed levels')
            st.caption('Source opening price and prior volatility proxy. Broker CSV must contain complete period history.')
            st.dataframe(native.round(3),hide_index=True)
            st.download_button('Export native levels',native.to_csv(index=False),'cfd_levels.csv')
        if not levels.empty:
            export=levels.copy()
            if basis is not None:
                export['CFD_lower_est']=export.Lower-basis; export['CFD_upper_est']=export.Upper-basis
                st.caption('Dynamic basis-converted futures levels (not fixed native CFD levels).')
                st.dataframe(export.round(3),hide_index=True)
            st.download_button('Export futures and converted levels',export.to_csv(index=False),symbol+'_levels.csv')
            st.download_button('Export historical anchors',archive().to_csv(index=False),'anchors.csv')
        st.subheader('Dynamic strike probabilities')
        expiry_date=st.date_input('Expiration date (UTC)',value=now.date()+timedelta(days=1),key=asset+'date')
        expiry_time=st.time_input('Expiration time (UTC; verify exchange contract)',value=datetime.strptime('20:00','%H:%M').time(),key=asset+'time')
        expiry=pd.Timestamp(datetime.combine(expiry_date,expiry_time),tz='UTC'); t=(expiry-now).total_seconds()/31536000
        spacing=st.number_input('Illustrative strike spacing',min_value=.01,value=float(step),key=asset+'step')
        if t>0:
            strikes=np.arange(-10,11)*spacing+round(f/spacing)*spacing; strikes=strikes[strikes>0]; p=probability(f,strikes,iv,t)
            st.caption(f'{t*8760:.2f} hours remaining · generated strike grid · expiration probabilities, not touch probabilities')
            st.dataframe(pd.DataFrame({'Strike':strikes,'CFD equivalent':shifted_strikes(strikes,basis) if basis is not None else np.nan,'Above %':100*p,'Below %':100*(1-p)}).round(2),hide_index=True)
        else: st.warning('Selected expiry has passed.')
    with b:
        st.write('Import a chain for the selected futures contract. IV is annual percent; expiry is UTC; OI is contracts. One row per strike/type/expiry.')
        template='strike,type,expiry_utc,iv_pct,oi\n'+f'{round(f/step)*step},C,{(datetime.now(timezone.utc)+timedelta(days=7)).isoformat()},20,100\n'
        st.download_button('Download example CSV (synthetic)',template,'chain_example.csv')
        upload=st.file_uploader('Options chain CSV',type='csv')
        if upload:
            try:
                x=pd.read_csv(upload); x=x[['strike','type','expiry_utc','iv_pct','oi']].copy()
                for col in ['strike','iv_pct','oi']: x[col]=pd.to_numeric(x[col],errors='raise')
                x['type']=x.type.str.upper(); x['expiry_utc']=pd.to_datetime(x.expiry_utc,utc=True)
                x['t']=(x.expiry_utc-pd.Timestamp.now(tz='UTC')).dt.total_seconds()/31536000
                if not ((x.strike>0)&(x.iv_pct>0)&(x.oi>=0)&(x.t>0)&x.type.isin(['C','P'])).all(): raise ValueError('Invalid or expired rows')
                x['above_pct']=100*probability(f,x.strike,x.iv_pct/100,x.t)
                x['gamma']=gamma(f,x.strike,x.iv_pct/100,x.t,r)
                x['gross_gex']=x.gamma*x.oi*mult*f*f*.01
                x['signed_proxy']=x.gross_gex*np.where(x.type=='C',1,-1)
                expiry=st.selectbox('Expiry',sorted(x.expiry_utc.unique())); x=x[x.expiry_utc==expiry]
                if basis is not None: x['CFD strike']=shifted_strikes(x.strike,basis)
                st.dataframe(x.drop(columns='t'),hide_index=True)
                st.bar_chart(x.pivot_table(index='CFD strike' if basis is not None else 'strike',columns='type',values='oi',aggfunc='sum',fill_value=0))
                st.bar_chart(x.groupby('CFD strike' if basis is not None else 'strike').signed_proxy.sum())
                st.metric('Signed GEX proxy / 1% move',f'{x.signed_proxy.sum():,.0f}')
                st.caption('Assumes calls positive and puts negative; actual dealer inventory is unknown. Gross gamma is unsigned. Standard GC/NQ multipliers only. Per-strike IV probabilities are approximations, not a coherent smile-implied distribution.')
            except Exception as e: st.error(str(e))
    with c:
        st.write('Latest available daily observations; no automatic news interpretation.')
        votes=[]; rows=[]
        for name,sym,weight in [('Dollar index','DX-Y.NYB',-1),('10-year nominal yield','^TNX',-1),('VIX','^VIX',0 if asset=='Gold' else -1)]:
            try:
                s=history(sym); change=float(s.iloc[-1]-s.iloc[-2]); rows.append([name,float(s.iloc[-1]),change,str(s.index[-1].date())]); votes.append(weight*np.sign(change))
            except Exception: rows.append([name,None,None,'unavailable'])
        st.dataframe(pd.DataFrame(rows,columns=['Factor','Latest','Daily change (native units)','Date']),hide_index=True)
        real=st.selectbox('Real yields direction (manual)',['Unknown','Rising','Falling','Flat']); fed=st.selectbox('Fed / economic surprise assessment (manual)',['Unknown','Hawkish','Dovish','Neutral'])
        for val,mapping in [(real,{'Rising':-1,'Falling':1,'Flat':0}),(fed,{'Hawkish':-1,'Dovish':1,'Neutral':0})]:
            if val in mapping: votes.append(mapping[val])
        score=sum(votes); st.metric('Heuristic macro bias','Insufficient data' if not votes else 'Bullish' if score>0 else 'Bearish' if score<0 else 'Neutral')
        st.caption('Uncalibrated equal-weight directional heuristic; not a probability. Correlated factors may double count. Review economic releases separately.')
    with d:
        h=st.selectbox('Horizon (trading sessions)',[1,5,21]); z=st.selectbox('Band sigma',[1,2,3]); st.caption('Historical volatility baseline: 20-session rolling realized volatility, known at anchor. Not historical options-IV backtest.')
        if st.button('Run backtest'):
            try:
                s=history(symbol,'5y'); ret=np.log(s/s.shift(1)); vol=ret.rolling(20).std()*np.sqrt(252); t=h/252
                lo=s*np.exp(-vol**2*t/2-z*vol*np.sqrt(t)); hi=s*np.exp(-vol**2*t/2+z*vol*np.sqrt(t)); future=s.shift(-h)
                x=pd.DataFrame({'lower':lo,'upper':hi,'future':future}).dropna().iloc[::h]; hit=(x.future>=x.lower)&(x.future<=x.upper)
                st.metric('Observed terminal coverage',f'{hit.mean():.1%}'); st.write(f'Samples: {len(x)}; model benchmark: {2*__import__("scipy").stats.norm.cdf(z)-1:.1%}')
                st.line_chart(x.tail(150)); st.caption('Non-overlapping sampled horizons. Continuous futures rolls can distort returns. No transaction costs or trading strategy P&L tested.')
            except Exception as e: st.error(str(e))
dashboard()
