# 새 번역 미리보기 (게시 안 함) + 알림 신청 수 확인 (이름 없이 숫자만)
import json, urllib.parse, bot
api=bot.api; lay=bot.load_guild_layout(); out={}
for f in bot.FEEDS:
    ids=bot.resolve_feed(f,lay); rows=[]
    ms=api("GET",f"/channels/{ids['src']}/messages",params={"limit":50})
    for m in sorted(ms,key=lambda m:int(m["id"])):
        t=bot.message_text(m)
        if m["type"]!=0 or not t: continue
        row={"id":m["id"]}
        for name in ("google","backup"):
            keep=bot._google
            bot._google_rest["until"]=0 if name=="google" else 9e18
            try: row[name]=bot.translate_ko(t,bot._sent_at(m["id"]))
            except Exception as e: row[name]="ERR "+str(e)
            if name=="google" and bot._google_rest["until"]: row["blocked"]=True
            if name=="google" and len(rows)>3 : pass
            if name=="backup" and len(rows)>=2: row.pop("backup",None)
        rows.append(row)
    out[f["key"]]=rows
    if ids.get("role"):
        e=urllib.parse.quote(f["signup_emoji"]); R={}
        for mid in ("1583044629148999723","1583386414983282689"):
            try: R[mid]={u["id"] for u in api("GET",f"/channels/{ids['dst']}/messages/{mid}/reactions/{e}",params={"limit":100}) if not u.get("bot")}
            except Exception as ex: R[mid]=set(); out["err"+mid]=str(ex)[:150]
        have={m["user"]["id"] for m in api("GET",f"/guilds/{ids['guild']}/members",params={"limit":1000}) if ids["role"] in m["roles"]}
        a,b=R.values(); out["signup"]={"old":len(a),"new":len(b),"old_only":len(a-b),"have":len(have),"old_only_without_role":len(a-b-have)}
json.dump(out,open("diag.json","w"),ensure_ascii=False,indent=1)
