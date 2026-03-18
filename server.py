from dotenv import load_dotenv
load_dotenv()
from fastapi import FastAPI, APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from starlette.middleware.cors import CORSMiddleware
import os
import httpx
import base64
from datetime import datetime, timezone

app = FastAPI(title="Dropship Research System - LIVE")
api = APIRouter(prefix="/api")

EBAY_APP_ID = os.environ.get('EBAY_APP_ID', '')
EBAY_CERT_ID = os.environ.get('EBAY_CERT_ID', '')
EBAY_DEV_ID = os.environ.get('EBAY_DEV_ID', '')

EBAY_AUTH_URL = "https://api.ebay.com/identity/v1/oauth2/token"
EBAY_BROWSE_URL = "https://api.ebay.com/buy/browse/v1"
EBAY_FINDING_URL = "https://svcs.ebay.com/services/search/FindingService/v1"

oauth_token_cache = {"token": None, "expires": 0}

async def get_ebay_oauth_token():
    global oauth_token_cache
    if not EBAY_APP_ID or not EBAY_CERT_ID:
        return None
    if oauth_token_cache["token"] and oauth_token_cache["expires"] > datetime.now().timestamp():
        return oauth_token_cache["token"]
    credentials = f"{EBAY_APP_ID}:{EBAY_CERT_ID}"
    encoded = base64.b64encode(credentials.encode()).decode()
    async with httpx.AsyncClient() as client:
        try:
            r = await client.post(EBAY_AUTH_URL, headers={"Content-Type":"application/x-www-form-urlencoded","Authorization":f"Basic {encoded}"}, data={"grant_type":"client_credentials","scope":"https://api.ebay.com/oauth/api_scope"})
            if r.status_code == 200:
                d = r.json()
                oauth_token_cache["token"] = d["access_token"]
                oauth_token_cache["expires"] = datetime.now().timestamp() + d.get("expires_in", 7200) - 60
                return oauth_token_cache["token"]
        except:
            pass
    return None

async def search_ebay(query: str, limit: int = 50, marketplace: str = "EBAY_IE"):
    token = await get_ebay_oauth_token()
    if not token:
        return {"error": "eBay API not configured", "items": []}
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            r = await client.get(f"{EBAY_BROWSE_URL}/item_summary/search", headers={"Authorization":f"Bearer {token}","X-EBAY-C-MARKETPLACE-ID":marketplace}, params={"q":query,"limit":limit,"sort":"price"})
            return r.json() if r.status_code == 200 else {"error": f"API Error: {r.status_code}", "items": []}
        except Exception as e:
            return {"error": str(e), "items": []}

async def search_sold(query: str, marketplace: str = "EBAY-IE"):
    if not EBAY_APP_ID:
        return {"error": "eBay API not configured"}
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            r = await client.get(EBAY_FINDING_URL, params={"OPERATION-NAME":"findCompletedItems","SERVICE-VERSION":"1.0.0","SECURITY-APPNAME":EBAY_APP_ID,"RESPONSE-DATA-FORMAT":"JSON","keywords":query,"itemFilter(0).name":"SoldItemsOnly","itemFilter(0).value":"true","paginationInput.entriesPerPage":"50","GLOBAL-ID":marketplace})
            return r.json() if r.status_code == 200 else {"error": f"Error: {r.status_code}"}
        except Exception as e:
            return {"error": str(e)}

def analyze(items: list, ali_cost: float = 0):
    if not items:
        return None
    prices, sellers = [], set()
    for i in items:
        try:
            p = float(i.get("price",{}).get("value",0))
            if p > 0: prices.append(p)
            s = i.get("seller",{}).get("username","")
            if s: sellers.add(s)
        except:
            pass
    if not prices:
        return None
    prices.sort()
    n = len(sellers)
    min_p,max_p,avg_p,med_p = prices[0],prices[-1],sum(prices)/len(prices),prices[len(prices)//2]
    comp_p = prices[max(0,len(prices)//4)]
    def calc(sp):
        if ali_cost<=0: return 0,0
        profit = sp - ali_cost - sp*0.157 - 0.30
        return round(profit,2), round((profit/sp)*100,1) if sp>0 else 0
    min_profit,min_m = calc(min_p)
    avg_profit,avg_m = calc(avg_p)
    comp_profit,comp_m = calc(comp_p)
    rec_p = round(ali_cost*2.2,2) if ali_cost>0 else avg_p
    rec_profit,rec_m = calc(rec_p)
    demand = min(100,len(prices)*2)
    comp_score = min(100,n*3)
    margin_score = min(100,max(0,comp_m*2)) if ali_cost>0 else 50
    final = max(0,min(100,(demand*0.4)+(margin_score*0.3)+(50*0.2)-(comp_score*0.3)))
    return {
        "total_listings":len(prices),"num_sellers":n,
        "prices":{"min":round(min_p,2),"max":round(max_p,2),"avg":round(avg_p,2),"median":round(med_p,2),"competitive":round(comp_p,2)},
        "margins":{"at_min_price":{"profit":min_profit,"margin_pct":min_m},"at_avg_price":{"profit":avg_profit,"margin_pct":avg_m},"at_competitive":{"profit":comp_profit,"margin_pct":comp_m},"recommended":{"price":rec_p,"profit":rec_profit,"margin_pct":rec_m}},
        "scores":{"demand":round(demand,1),"competition":round(comp_score,1),"margin":round(margin_score,1),"final":round(final,1)},
        "ali_cost":ali_cost,"market_saturation":"low" if n<15 else "medium" if n<30 else "high"
    }

def recommend(a,cost):
    if not a or cost<=0:
        return {"action":"NEED_COST","message":"Podaj koszt z AliExpress","suggested_price":0,"expected_profit":0}
    f,m,c = a["scores"]["final"],a["margins"]["at_competitive"]["margin_pct"],a["num_sellers"]
    if f>=50 and m>=25 and c<30:
        return {"action":"RECOMMEND","message":f"✅ Dobry produkt! Marża {m}%","suggested_price":a["margins"]["recommended"]["price"],"expected_profit":a["margins"]["at_competitive"]["profit"]}
    elif m>=20 and c<40:
        return {"action":"CONSIDER","message":f"⚠️ Rozważ. Marża {m}%","suggested_price":a["margins"]["recommended"]["price"],"expected_profit":a["margins"]["at_competitive"]["profit"]}
    elif m<15:
        return {"action":"AVOID_MARGIN","message":f"❌ Za niska marża ({m}%)","suggested_price":0,"expected_profit":0}
    elif c>=40:
        return {"action":"AVOID_COMPETITION","message":f"❌ Za dużo konkurencji ({c} sprzedawców)","suggested_price":0,"expected_profit":0}
    return {"action":"NEUTRAL","message":f"🤔 Wymaga analizy. Score: {f}","suggested_price":a["margins"]["recommended"]["price"],"expected_profit":0}

@api.get("/status")
async def status():
    t = await get_ebay_oauth_token()
    return {"ebay_connected":t is not None,"has_credentials":bool(EBAY_APP_ID and EBAY_CERT_ID),"timestamp":datetime.now(timezone.utc).isoformat()}

@api.get("/search")
async def search_products(q:str,ali_cost:float=0,marketplace:str="EBAY_IE"):
    if not q: raise HTTPException(400,"Query required")
    res = await search_ebay(q,50,marketplace)
    if "error" in res: return {"error":res["error"],"items":[],"analysis":None}
    items = res.get("itemSummaries",[])
    a = analyze(items,ali_cost)
    formatted = [{"id":i.get("itemId",""),"title":i.get("title",""),"price":float(i.get("price",{}).get("value",0)),"image":i.get("image",{}).get("imageUrl",""),"seller":i.get("seller",{}).get("username",""),"item_url":i.get("itemWebUrl","")} for i in items[:20] if i.get("price")]
    return {"query":q,"marketplace":marketplace,"ali_cost":ali_cost,"total_found":res.get("total",len(items)),"items":formatted,"analysis":a}

@api.get("/sold")
async def sold_items(q:str,marketplace:str="EBAY-IE"):
    res = await search_sold(q,marketplace)
    if "error" in res: return {"error":res["error"],"items":[]}
    try:
        items = res.get("findCompletedItemsResponse",[{}])[0].get("searchResult",[{}])[0].get("item",[])
        formatted = [{"title":i.get("title",[""])[0],"price":float(i.get("sellingStatus",[{}])[0].get("currentPrice",[{}])[0].get("__value__","0")),"item_url":i.get("viewItemURL",[""])[0]} for i in items[:30]]
        prices = [x["price"] for x in formatted if x["price"]>0]
        return {"query":q,"sold_count":len(formatted),"avg_sold_price":round(sum(prices)/len(prices),2) if prices else 0,"items":formatted}
    except:
        return {"error":"Parse error","items":[]}

@api.post("/analyze")
async def analyze_product(data:dict):
    q,cost,mkt = data.get("query",""),float(data.get("ali_cost",0)),data.get("marketplace","EBAY_IE")
    if not q: raise HTTPException(400,"Query required")
    cur = await search_products(q=q,ali_cost=cost,marketplace=mkt)
    sold_mkt = "EBAY-IE" if mkt=="EBAY_IE" else "EBAY-GB"
    sold = await sold_items(q=q,marketplace=sold_mkt)
    a = cur.get("analysis",{})
    if a and sold.get("avg_sold_price"):
        a["sold_data"] = {"count":sold.get("sold_count",0),"avg_price":sold.get("avg_sold_price",0)}
        if cost>0:
            sp = sold["avg_sold_price"]
            profit = sp-cost-sp*0.157-0.30
            a["margins"]["at_sold_avg"] = {"price":sp,"profit":round(profit,2),"margin_pct":round((profit/sp)*100,1)}
    return {"query":q,"ali_cost":cost,"marketplace":mkt,"current_listings":cur.get("items",[])[:10],"sold_items":sold.get("items",[])[:10],"analysis":a,"recommendation":recommend(a,cost) if a else None}

@api.get("/dashboard")
async def dashboard():
    return {"ebay_connected":bool(oauth_token_cache.get("token")),"has_credentials":bool(EBAY_APP_ID and EBAY_CERT_ID)}

app.add_middleware(CORSMiddleware,allow_origins=["*"],allow_methods=["*"],allow_headers=["*"],allow_credentials=True)
app.include_router(api)

HTML='''<!DOCTYPE html>
<html lang="pl"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Dropship Research - LIVE eBay</title><script src="https://cdn.tailwindcss.com"></script><style>body{background:#0a0a0f;color:#e2e8f0}.card{background:#0f172a;border:1px solid #1e293b;border-radius:12px}.btn{padding:8px 16px;border-radius:8px;font-weight:500;cursor:pointer}.btn-primary{background:#059669;color:#fff}.btn-primary:hover{background:#047857}input,select{background:#1e293b;border:1px solid #334155;border-radius:8px;padding:10px 14px;color:#fff;width:100%}input:focus,select:focus{outline:none;border-color:#059669}table{width:100%;border-collapse:collapse}th,td{padding:10px;text-align:left;border-bottom:1px solid #1e293b}th{background:#0f172a;font-size:11px;text-transform:uppercase;color:#64748b}.score-bar{height:8px;background:#1e293b;border-radius:4px}.score-fill{height:100%;border-radius:4px}</style></head><body><div class="min-h-screen"><header class="border-b border-slate-800 px-6 py-4"><div class="flex items-center justify-between max-w-6xl mx-auto"><div class="flex items-center gap-3"><div class="w-10 h-10 bg-emerald-600 rounded-lg flex items-center justify-center font-bold">DS</div><div><h1 class="text-lg font-bold">Dropship Research</h1><p class="text-xs text-slate-500">Live eBay Market Data</p></div></div><div id="status" class="flex items-center gap-2"><span class="w-2 h-2 rounded-full bg-yellow-500"></span><span class="text-xs text-slate-400">Checking...</span></div></div></header><main class="max-w-6xl mx-auto p-6"><div class="card p-6 mb-6"><h2 class="text-lg font-semibold mb-4">Szukaj produktu na eBay</h2><div class="grid md:grid-cols-4 gap-4"><div class="md:col-span-2"><label class="text-xs text-slate-500 mb-1 block">Nazwa produktu (po angielsku)</label><input type="text" id="q" placeholder="np. LED strip lights RGB" value="LED strip lights RGB"></div><div><label class="text-xs text-slate-500 mb-1 block">Koszt AliExpress (EUR)</label><input type="number" id="cost" placeholder="np. 5.50" step="0.01" value="4.50"></div><div><label class="text-xs text-slate-500 mb-1 block">Rynek</label><select id="mkt"><option value="EBAY_IE">eBay Irlandia</option><option value="EBAY_GB">eBay UK</option></select></div></div><button onclick="analyze()" class="btn btn-primary mt-4">Analizuj rynek</button></div><div id="results"></div></main></div><script>const API='/api';async function checkStatus(){try{const r=await fetch(API+'/status');const d=await r.json();document.getElementById('status').innerHTML=d.ebay_connected?'<span class="w-2 h-2 rounded-full bg-emerald-500"></span><span class="text-xs text-emerald-400">eBay Connected</span>':d.has_credentials?'<span class="w-2 h-2 rounded-full bg-yellow-500"></span><span class="text-xs text-yellow-400">Connecting...</span>':'<span class="w-2 h-2 rounded-full bg-red-500"></span><span class="text-xs text-red-400">No API Keys - set EBAY_APP_ID and EBAY_CERT_ID</span>';}catch(e){document.getElementById('status').innerHTML='<span class="w-2 h-2 rounded-full bg-red-500"></span><span class="text-xs text-red-400">Offline</span>';}}async function analyze(){const q=document.getElementById('q').value;const cost=parseFloat(document.getElementById('cost').value)||0;const mkt=document.getElementById('mkt').value;if(!q){alert('Wpisz nazwę produktu');return;}document.getElementById('results').innerHTML='<div class="card p-8 text-center text-slate-400">Pobieram dane z eBay...</div>';try{const r=await fetch(API+'/analyze',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query:q,ali_cost:cost,marketplace:mkt})});const d=await r.json();render(d);}catch(e){document.getElementById('results').innerHTML='<div class="card p-6 text-red-400">Błąd: '+e.message+'</div>';}}function render(d){const a=d.analysis||{};const r=d.recommendation||{};const p=a.prices||{};const m=a.margins||{};const s=a.scores||{};let rc='bg-slate-800';if(r.action==='RECOMMEND')rc='bg-emerald-900/50 border border-emerald-500';else if(r.action?.startsWith('AVOID'))rc='bg-red-900/50 border border-red-500';else if(r.action==='CONSIDER')rc='bg-yellow-900/50 border border-yellow-500';document.getElementById('results').innerHTML=`<div class="grid lg:grid-cols-3 gap-6 mb-6"><div class="lg:col-span-3 card p-6 ${rc}"><h3 class="font-semibold mb-2">Rekomendacja</h3><p class="text-lg">${r.message||'Brak danych'}</p>${r.suggested_price?`<p class="text-sm text-slate-400 mt-2">Sugerowana cena: <strong class="text-emerald-400">€${r.suggested_price}</strong> | Oczekiwany zysk: <strong class="text-emerald-400">€${r.expected_profit}</strong></p>`:''}</div><div class="card p-5"><h3 class="font-semibold mb-4 text-sm">Ceny na eBay (LIVE)</h3><div class="space-y-2"><div class="flex justify-between"><span class="text-slate-400">Min:</span><span class="font-bold">€${p.min||'-'}</span></div><div class="flex justify-between"><span class="text-slate-400">Średnia:</span><span class="font-bold">€${p.avg||'-'}</span></div><div class="flex justify-between"><span class="text-slate-400">Konkurencyjna:</span><span class="font-bold text-cyan-400">€${p.competitive||'-'}</span></div><div class="flex justify-between"><span class="text-slate-400">Max:</span><span class="font-bold">€${p.max||'-'}</span></div></div></div><div class="card p-5"><h3 class="font-semibold mb-4 text-sm">Konkurencja</h3><div class="space-y-2"><div class="flex justify-between"><span class="text-slate-400">Ofert:</span><span class="font-bold">${a.total_listings||'-'}</span></div><div class="flex justify-between"><span class="text-slate-400">Sprzedawców:</span><span class="font-bold ${(a.num_sellers||0)>30?'text-red-400':'text-green-400'}">${a.num_sellers||'-'}</span></div><div class="flex justify-between"><span class="text-slate-400">Nasycenie:</span><span>${a.market_saturation==='high'?'🔴 Wysokie':a.market_saturation==='medium'?'🟡 Średnie':'🟢 Niskie'}</span></div>${a.sold_data?`<div class="flex justify-between"><span class="text-slate-400">Sprzedanych:</span><span class="font-bold">${a.sold_data.count}</span></div><div class="flex justify-between"><span class="text-slate-400">Śr. cena sprzedaży:</span><span class="text-emerald-400 font-bold">€${a.sold_data.avg_price}</span></div>`:''}</div></div><div class="card p-5"><h3 class="font-semibold mb-4 text-sm">Twoja marża (koszt: €${d.ali_cost||0})</h3>${d.ali_cost>0?`<div class="space-y-2"><div class="flex justify-between"><span class="text-slate-400">Przy min:</span><span class="${(m.at_min_price?.margin_pct||0)<15?'text-red-400':''}">€${m.at_min_price?.profit||'-'} (${m.at_min_price?.margin_pct||'-'}%)</span></div><div class="flex justify-between"><span class="text-slate-400">Przy konkurencyjnej:</span><span class="text-cyan-400">€${m.at_competitive?.profit||'-'} (${m.at_competitive?.margin_pct||'-'}%)</span></div>${m.at_sold_avg?`<div class="flex justify-between"><span class="text-slate-400">Przy śr. sprzedaży:</span><span class="text-emerald-400">€${m.at_sold_avg.profit} (${m.at_sold_avg.margin_pct}%)</span></div>`:''}</div>`:'<p class="text-slate-500">Wpisz koszt AliExpress</p>'}</div></div><div class="card p-5 mb-6"><h3 class="font-semibold mb-4">Ocena produktu</h3><div class="grid md:grid-cols-4 gap-6"><div><div class="flex justify-between mb-1"><span class="text-xs text-slate-400">Popyt</span><span class="font-bold text-blue-400">${s.demand||0}</span></div><div class="score-bar"><div class="score-fill bg-blue-500" style="width:${s.demand||0}%"></div></div></div><div><div class="flex justify-between mb-1"><span class="text-xs text-slate-400">Konkurencja</span><span class="font-bold text-red-400">${s.competition||0}</span></div><div class="score-bar"><div class="score-fill bg-red-500" style="width:${s.competition||0}%"></div></div></div><div><div class="flex justify-between mb-1"><span class="text-xs text-slate-400">Marża</span><span class="font-bold text-emerald-400">${s.margin||0}</span></div><div class="score-bar"><div class="score-fill bg-emerald-500" style="width:${s.margin||0}%"></div></div></div><div><div class="flex justify-between mb-1"><span class="text-xs text-slate-400">WYNIK</span><span class="font-bold text-amber-400">${s.final||0}</span></div><div class="score-bar"><div class="score-fill bg-amber-500" style="width:${s.final||0}%"></div></div></div></div></div><div class="card p-5 mb-6"><h3 class="font-semibold mb-4">Aktualne oferty na eBay</h3><div class="overflow-x-auto"><table><thead><tr><th>Produkt</th><th>Cena</th><th>Sprzedawca</th><th>Link</th></tr></thead><tbody>${(d.current_listings||[]).map(i=>`<tr><td class="max-w-xs truncate">${i.title}</td><td class="font-bold">€${i.price}</td><td class="text-slate-400">${i.seller}</td><td><a href="${i.item_url}" target="_blank" class="text-cyan-400">Zobacz</a></td></tr>`).join('')}</tbody></table></div></div>${d.sold_items?.length?`<div class="card p-5"><h3 class="font-semibold mb-4">Ostatnio sprzedane</h3><div class="overflow-x-auto"><table><thead><tr><th>Produkt</th><th>Cena</th><th>Link</th></tr></thead><tbody>${d.sold_items.map(i=>`<tr><td class="max-w-xs truncate">${i.title}</td><td class="font-bold text-emerald-400">€${i.price}</td><td><a href="${i.item_url}" target="_blank" class="text-cyan-400">Zobacz</a></td></tr>`).join('')}</tbody></table></div></div>`:''}`;}checkStatus();</script></body></html>'''

@app.get("/",response_class=HTMLResponse)
async def root():
    return HTML
