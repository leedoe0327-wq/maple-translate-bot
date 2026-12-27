import json,os,re,time,bot,llm
from terms import TERMS,NAMES
def hits(t):
    d={}
    for m in bot._NAMES_RE.finditer(t): d[m.group(0)]=NAMES[re.sub(r"\s+"," ",m.group(0))]
    for m in bot._TERMS_RE.finditer(t): d[m.group(0)]=bot._TERMS[re.sub(r"\s+"," ",m.group(0)).lower()]
    return d
S=["Hard Lotus and Verus Hilla now drop more Sol Erda Fragments. Star Force cost is reduced by 30% during Sunny Sunday.\nFixed an issue where Night Lord and Dawn Warrior Origin Skills dealt less Final Damage than intended.",
"Create a Hyper Burning character and receive an Eternal Rebirth Flame, 100 Spell Traces and 500,000,000 mesos."]
ids_=["1585152261556936854","1585075748098674882","1585094213069050020","1586196652719603836","1586250625598103716","1585436330077462703"]
T=[(None,x) for x in S]; lay=bot.load_guild_layout()
for f in bot.FEEDS:
    ids=bot.resolve_feed(f,lay)
    T+=[(m["id"],bot.message_text(m)) for m in bot.api("GET",f"/channels/{ids['src']}/messages",params={"limit":50}) if m["id"] in ids_]
out=[]
for mid,t in T:
    src,saved,times=bot._prepare(t,bot._sent_at(mid) if mid else None); s=time.time()
    try: r=llm.translate(src,hits(src)); ok=sorted(bot._TOKEN.findall(r))==sorted(bot._TOKEN.findall(src))
    except Exception as e: r,ok="ERR "+repr(e)[:200],False
    out.append([mid,round(time.time()-s),ok,r])
json.dump(out,open("out.json","w"),ensure_ascii=False,indent=1)
# 2차
