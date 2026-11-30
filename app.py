import streamlit as st
import pandas as pd
import numpy as np
import yfinance as yf
from datetime import datetime, timezone, timedelta
from engine import probability,bounds,gamma
from levels import fixed_levels,archive
from cfd import aligned_basis, shifted_strikes, manual_bars
st.set_page_config(page_title='GC / NQ Quant Terminal v2.1',layout='wide')
st.markdown("""<style>
.block-container {padding-top: 4rem; padding-bottom: 2rem; max-width: 1350px;}
[data-testid="stMetric"] {background:#1a1a1a;border:1px solid #303030;border-radius:12px;padding:14px 16px;}
[data-testid="stMetricValue"] {font-size:1.65rem;}
[data-testid="stSidebar"] {border-right:1px solid #303030;}
.stTabs [data-baseweb="tab-list"] {gap:18px;}
.stTabs [data-baseweb="tab"] {padding:10px 4px;}
h1 {font-size:2rem!important;letter-spacing:-.04em;}
h2,h3 {letter-spacing:-.025em;}
</style>""",unsafe_allow_html=True)
st.title('Quant Terminal')
st.caption('MARKET RESEARCH  /  CFD & FUTURES  /  v2.3')
@st.cache_resource
def feed_state():
    import threading
    return {},threading.RLock()
def bars(symbol,period='2y',interval='1d'):
    import time
    state,lock=feed_state()
    key=(symbol,period,interval)
    with lock:
        old=state.get(key)
        if old and time.monotonic()<old[0]:
            if isinstance(old[1],Exception): raise ValueError(str(old[1]))
            return old[1].copy()
        try:
            result=fetch_bars(symbol,period,interval)
            state[key]=(time.monotonic()+(3600 if interval=='1d' else 900),result)
            return result.copy()
        except Exception as e:
            state[key]=(time.monotonic()+1800,ValueError(str(e)))
            raise
def fetch_bars(symbol,period='2y',interval='1d'):
    if symbol in ('DUK:XAUUSD','DUK:NAS100'):
        import requests
        instrument='xauusd' if symbol.endswith('XAUUSD') else 'usatechidxusd'
        end=pd.Timestamp.now(tz='UTC')
        start=end-pd.Timedelta(days=730 if interval=='1d' else 5)
        response=requests.get('https://freeserv.dukascopy.com/2.0/index.php',params={'path':'chart/json3','instrument':instrument,'offer_side':'B','interval':'1DAY' if interval=='1d' else '15MIN','splits':'true','stocks':'true','from':int(start.timestamp()*1000),'to':int(end.timestamp()*1000)},timeout=15)
        if response.status_code==429: raise ValueError('Dukascopy rate limited (HTTP 429). Automatic retry after cooldown.')
        response.raise_for_status()
        data=response.json()
        if not isinstance(data,list) or not data: raise ValueError('Dukascopy feed unavailable')
        d=pd.DataFrame([[row[0],row[1],row[3],row[4],row[2]] for row in data],columns=['time','Open','High','Low','Close'])
        d.index=pd.to_datetime(d.pop('time'),unit='ms',utc=True)
        d=d.apply(pd.to_numeric,errors='coerce').dropna()
        if d.empty or not (d.Close>0).all(): raise ValueError('Invalid Dukascopy bars')
        return d.sort_index()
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
st.sidebar.caption('XAUUSD / NAS100')
proxy='DUK:XAUUSD' if asset=='Gold' else 'DUK:NAS100'
with st.sidebar.expander('Data settings'):
    proxy=st.text_input('Reference symbol',proxy,key=asset+'proxy')
    manual=st.file_uploader('Broker daily OHLC CSV',type='csv',key=asset+'ohlc')
    auto=st.checkbox('Auto refresh every 15 minutes',True)
    manual_price=st.number_input('Broker quote (optional)',min_value=0.,value=0.,key=asset+'manual')

@st.fragment(run_every='15m' if auto else None)
def dashboard():
    left,right=st.columns([4,1])
    now=pd.Timestamp.now(tz='UTC')
    left.caption(now.tz_convert('Asia/Kolkata').strftime('Refresh: %d %b · %H:%M IST')+'  ·  Delayed reference feeds')
    if right.button('Refresh',use_container_width=True): st.cache_data.clear()
    notes=[]
    try:
        daily=bars(symbol); vs=history(volsym); iv=float(vs.iloc[-1])/100
        notes.append(f'Volatility: {volsym} · {vs.index[-1].date()}')
        if (now.date()-vs.index[-1].date()).days>4: st.warning('Volatility observation is old.')
    except Exception as e: st.error(str(e)); return
    try:
        intra=bars(symbol,'5d','15m'); f=float(intra.Close.dropna().iloc[-1]); ts=intra.Close.dropna().index[-1]; notes.append(f'Futures bar: {ts}')
        if now-pd.Timestamp(ts).tz_convert('UTC')>pd.Timedelta(minutes=45): st.warning('Futures quote older than 45 minutes; market may be closed.')
    except Exception as e:
        f=float(daily.Close.iloc[-1]); st.warning(f'Intraday unavailable; daily bar fallback {daily.index[-1]}: {e}')
    try:
        rate,rd=treasury(); r=rate/100; notes.append(f'FRED Treasury observation: {rd}')
        if (now.date()-pd.Timestamp(rd).date()).days>7: st.warning('Treasury rate is old.')
    except Exception:
        r=st.number_input('Treasury unavailable: manual rate %',value=4.)/100
    cfd_quote=None
    source='Unavailable'
    cb=None; basis=None
    try:
        cb=manual_bars(manual) if manual else bars(proxy)
        notes.append('Anchor source: '+('broker CSV' if manual else proxy)+' · '+str(cb.index[-1]))
    except Exception as e:
        notes.append('CFD daily feed: '+str(e))
        if asset=='Nasdaq' and not manual:
            try:
                cb=bars('^NDX'); proxy_fallback=True; notes.append('Nasdaq cash index fallback, not CFD')
            except Exception: pass
    with st.expander('Basis & broker calibration'):
        mode=st.radio('Basis source',['Matched proxy bars','Manual synchronized quotes','Disabled'],horizontal=True)
    if mode=='Matched proxy bars':
        try:
            basis,ts,fp,cp=aligned_basis(bars(symbol,'5d','15m'),bars(proxy,'5d','15m'))
            cfd_quote=cp; source=proxy
            notes.append(f'Matched bar: {ts} · futures {fp:.2f}, reference {cp:.2f}')
            if now-ts>pd.Timedelta(minutes=45): st.warning('Matched basis is stale; conversion is indicative only.')
        except Exception as e: notes.append('Matched basis unavailable: '+str(e))
    elif mode=='Manual synchronized quotes':
        mf=st.number_input('Matching futures quote',min_value=0.,value=0.)
        mc=st.number_input('Broker CFD quote at same instant',min_value=0.,value=0.)
        stamp=st.text_input('Quote timestamp (UTC ISO format)')
        if mf and mc and stamp:
            try:
                ts=pd.to_datetime(stamp,utc=True); basis=mf-mc
                if abs(now-ts)>pd.Timedelta(minutes=15): st.warning('Manual basis timestamp is not recent.')
            except Exception: st.warning('Invalid timestamp')
    if cfd_quote is None:
        try:
            q=bars(proxy,'5d','15m').Close.dropna(); cfd_quote=float(q.iloc[-1]); source=proxy; notes.append('Unmatched reference quote: '+str(q.index[-1]))
        except Exception: pass
    if manual_price>0: cfd_quote=manual_price; source='Manual broker quote (not used for automatic basis)'
    cols=st.columns(4)
    cols[0].metric('XAUUSD' if asset=='Gold' else 'NAS100',f'{cfd_quote:,.2f}' if cfd_quote is not None else '—')
    cols[1].metric('GC futures' if asset=='Gold' else 'NQ futures',f'{f:,.2f}')
    cols[2].metric('Annual IV',f'{iv:.2%}')
    cols[3].metric('Basis',f'{basis:+.2f}' if basis is not None else '—')
    st.caption('CFD quote source: '+source+' · Risk-free rate: '+f'{r:.2%}')
    if cfd_quote is None: st.info('Reference feed unavailable. Enter a broker quote in Data settings, or use synchronized quotes for basis conversion.')
    with st.expander('Feed timestamps & diagnostics'):
        for note in notes: st.caption(note)
    a,b,c,d=st.tabs(['Probability & ranges','Options & gamma','Macro','Backtest'])
    with a:
        levels=fixed_levels(symbol,daily,vs)
        st.subheader('Expected ranges')
        display=levels
        display_source='Futures reference (not CFD)'
        if cb is not None:
            try:
                import tempfile
                if manual:
                    with tempfile.TemporaryDirectory() as tmp:
                        candidate=fixed_levels('broker:'+asset,cb,vs,db=tmp+'/anchors.db')
                else:
                    candidate=fixed_levels('CFD:'+('^NDX' if locals().get('proxy_fallback',False) else proxy),cb,vs)
                if not candidate.empty:
                    display=candidate
                    display_source='Broker CSV' if manual else ('Cash index reference' if locals().get('proxy_fallback',False) else proxy+' reference')
            except Exception as e: st.caption('Reference levels unavailable: '+str(e))
        st.caption(display_source+' · Fixed period opening anchors · Terminal ranges, not guaranteed highs/lows')
        if not display.empty:
            cards=st.columns(3)
            for card,horizon in zip(cards,['Daily','Weekly','Monthly']):
                rows=display[display.Horizon==horizon]
                with card:
                    st.markdown('**'+horizon+'**')
                    if not rows.empty:
                        st.metric('Opening anchor',f'{rows.Anchor.iloc[0]:,.2f}')
                        table=rows[['Sigma','Lower','Upper']].copy()
                        st.dataframe(table,hide_index=True,use_container_width=True,column_config={'Lower':st.column_config.NumberColumn(format='%.2f'),'Upper':st.column_config.NumberColumn(format='%.2f')})
                        st.caption(str(rows.Period.iloc[0])+' · IV '+f'{rows.IV_pct.iloc[0]:.2f}%')
                    else: st.caption('Unavailable')
        else: st.warning('No valid period anchors available.')
        if cb is not None:
            # Uploaded broker anchors are session-local, not shared across visitors.
            import tempfile
            if manual:
                with tempfile.TemporaryDirectory() as tmp:
                    native=fixed_levels('broker:'+asset,cb,vs,db=tmp+'/anchors.db')
            else:
                native=fixed_levels('CFD:'+('^NDX' if locals().get('proxy_fallback',False) else proxy),cb,vs)
            st.caption('Cash index fallback (not CFD)' if locals().get('proxy_fallback',False) else 'Native reference fixed levels')
            st.caption('Source opening price and prior volatility proxy. Broker CSV must contain complete period history.')
            st.dataframe(native.round(3),hide_index=True)
            st.download_button('Export native levels',native.to_csv(index=False),'cfd_levels.csv')
        if not levels.empty:
            with st.expander('Futures fixed levels'):
                st.dataframe(levels.round(2),hide_index=True)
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
