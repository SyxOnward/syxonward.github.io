import json, re, time, datetime as dt, pathlib, urllib.request, concurrent.futures, os
from zoneinfo import ZoneInfo
now=dt.datetime.now(ZoneInfo("Asia/Shanghai"))
today=now.date().isoformat()
start=now.date().replace(day=28 if today.endswith("02-29") else now.day,year=now.year-1).isoformat()
file=pathlib.Path("data.js")
market=json.loads(file.read_text(encoding="utf-8-sig").split("=",1)[1])
days=market["days"]
def get(url,raw=False):
    for attempt in range(3):
        try:
            req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0","Referer":"https://data.10jqka.com.cn/" if "10jqka" in url else "https://finance.sina.com.cn/"})
            with urllib.request.urlopen(req,timeout=15) as f: data=f.read()
            return data.decode("gb18030","replace") if raw else json.loads(data)
        except Exception:
            if attempt==2: raise
            time.sleep(2)
def sym(c):
    assert re.fullmatch(r"\d{6}",c)
    return ("sh" if c.startswith("6") else "sz" if c.startswith(("0","3")) else "bj")+c
def history(k):
    return get("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?scale=240&ma=no&datalen=35&symbol="+k)
def pool(d):
    date=d.replace("-","")
    try:
        a=get("https://push2ex.eastmoney.com/getTopicZTPool?ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt&Pageindex=0&pagesize=1000&sort=fbt:asc&date="+date)["data"]
        assert str(a["qdate"])>=date and len(a["pool"])==a["tc"]>0
        return {s["c"]:(s["n"],round(s["p"]/1000,2)) for s in a["pool"]}
    except Exception:
        out={}
        for page in range(1,12):
            a=get(f"https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool?page={page}&limit=200&field=199112,10,code,name&filter=HS,GEM2STAR&order_field=330324&order_type=0&date={date}")["data"]
            out.update({s["code"]:(s["name"],float(s["latest"])) for s in a["info"]})
            if page>=a["page"]["count"]: break
        assert len(out)==a["page"]["total"]>0
        return out
def quotes(batch):
    text=get("https://qt.gtimg.cn/q="+",".join(map(sym,batch)),True)
    result={}
    for line in text.splitlines():
        f=line.split("~")
        if len(f)>34 and len(f[30])>=8 and f[33] and f[3] and f[6]:
            t=f[30]
            if float(f[6])>0 and float(f[33])>=float(f[3])>0:
                result[f[2]]=(t[:4]+"-"+t[4:6]+"-"+t[6:8],float(f[33]),float(f[3]))
    return result
cal=[a["day"] for a in history("sh000001")]
latest=quotes(["600000"]).get("600000")
if latest and latest[0]==today and cal[-1]<today: cal.append(today)
assert days[-1]["next"] in cal and cal[-1]<=today
last=days[-1]["next"]
if cal[-1]==last and last<today and os.getenv("GITHUB_EVENT_NAME")=="schedule" and market.get("cloud"):
    print("No new trading day")
    raise SystemExit
days[:]=[d for d in days if d["next"]>=start]
for d in days:
    if d["date"]<start:
        for row in d["rows"]:
            row.pop("peak",None)
            row.pop("waiting",None)
targets=cal[cal.index(last)+1:] or [last]
if market.get("live") and last!=targets[0]: targets.insert(0,last)
for target in targets:
    prev=cal[cal.index(target)-1]
    stocks=pool(prev)
    repeat=days[-1]["next"]==target
    old=days.pop() if repeat else None
    active=[r for d in days for r in d["rows"] if r.get("peak") or r.get("waiting")]
    codes=sorted(set(stocks)|{r["code"] for r in active})
    prices={}
    with concurrent.futures.ThreadPoolExecutor(4) as ex:
        if target==cal[-1]:
            for result in ex.map(quotes,[codes[i:i+50] for i in range(0,len(codes),50)]):
                prices.update(result)
        def fill(c):
            for a in reversed(history(sym(c)) or []):
                if a["day"]==target and float(a["volume"])>0 and float(a["high"])>=float(a["close"])>0:
                    return c,(target,float(a["high"]),float(a["close"]))
            return c,None
        missing=[c for c in codes if prices.get(c,[None])[0]!=target]
        for c,value in ex.map(fill,missing):
            if value: prices[c]=value
            else: prices.pop(c,None)
    assert len(prices)>=len(codes)*.90, "Too many missing prices"
    rows=[]
    checked=0
    for c,(name,p) in stocks.items():
        if c not in prices: continue
        _,high,close=prices[c]
        checked+=1
        if high<p:
            rows.append(dict(code=c,name=name,p=p,h=high,close=close,peak=high))
    print("Pool",len(stocks),"valid",checked,"missing",sorted(set(stocks)-set(prices)))
    assert checked>=len(stocks)*.8 and (not old or checked>=old["checked"]), "Incomplete daily data"
    for r in active:
        value=prices.get(r["code"])
        if not value:
            if "peak" in r: r["waiting"]=target; r["prior"]=r["peak"]
            r.pop("peak",None)
        elif value[1]>=r["p"]:
            r.pop("peak",None)
            r.pop("waiting",None)
            r.pop("prior",None)
        elif r.get("waiting",target)==target:
            r["peak"]=max(r.get("peak",r.get("prior",0)),value[1])
            r.pop("waiting",None)
        if "peak" in r: r.pop("prior",None)
    days.append(dict(date=prev,next=target,total=len(stocks),checked=checked,rows=rows))
    print(target,"pool",len(stocks),"checked",checked,"hits",len(rows),"quotes",len(prices))
market.setdefault("initialUnknown",market["unknown"])
market["unknown"]=market["initialUnknown"]+sum("waiting" in r for d in days for r in d["rows"])
market.update(time=now.strftime("%Y-%m-%d %H:%M:%S"),cloud=True,live=cal[-1]==today and now.hour<15)
peaks=[r for d in days for r in d["rows"] if "peak" in r]
assert all(0<r["h"]<=r["peak"]<r["p"] for r in peaks)
print("Active",len(peaks),"stocks",len({r["code"] for r in peaks}))
file.write_text("window.market="+json.dumps(market,ensure_ascii=False,separators=(",",":")),encoding="utf8")

