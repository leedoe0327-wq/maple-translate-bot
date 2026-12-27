# 1회성 정리: 예전 번역 글을 새 방식으로 다시 써 줌(수정이라 알림 없음), 중복 신청글(반응 0개) 삭제
import json, re, time, urllib.parse, bot
api=bot.api; lay=bot.load_guild_layout(); out={}
me=api("GET","/users/@me")["id"]
for f in bot.FEEDS:
    ids=bot.resolve_feed(f,lay); pat=re.compile(rf"/channels/{ids['guild']}/{ids['src']}/(\d+)"); log=[]
    ms=sorted(api("GET",f"/channels/{ids['dst']}/messages",params={"limit":100}),key=lambda m:int(m["id"]))
    for i,m in enumerate(ms):
        e=(m.get("embeds") or [{}])[0]
        if m["author"]["id"]!=me or e.get("title")!=f["title"] or "(본문 없음" in (e.get("description") or ""): continue
        if e.get("url"): log.append([m["id"],"already"]); continue
        hit=pat.search(((ms[i+1].get("embeds") or [{}])[0]).get("url") or "") if i+1<len(ms) else None
        if not hit: log.append([m["id"],"no source"]); continue
        try: bot.rewrite(m,hit.group(1),f,ids); log.append([m["id"],"ok"])
        except Exception as x: log.append([m["id"],str(x)[:200]])
        time.sleep(1)
    out[f["key"]]=log
    if ids.get("role"):
        dup="1583386414983282689"; em=urllib.parse.quote(f["signup_emoji"])
        try:
            n=[u for u in api("GET",f"/channels/{ids['dst']}/messages/{dup}/reactions/{em}",params={"limit":100}) if u["id"]!=me]
            if not n: api("DELETE",f"/channels/{ids['dst']}/messages/{dup}"); out["dup"]="deleted"
            else: out["dup"]=f"kept ({len(n)})"
        except Exception as x: out["dup"]=str(x)[:200]
        time.sleep(100)
        out["have_role"]=sum(ids["role"] in m["roles"] for m in api("GET",f"/guilds/{ids['guild']}/members",params={"limit":1000}))
    ms=api("GET",f"/channels/{ids['dst']}/messages",params={"limit":100})
    out[f["key"]+"_left"]=[(e.get("description") or "")[:80] for m in ms for e in m.get("embeds",[]) if "번역 서비스 오류" in (e.get("description") or "") or "google" in (e.get("description") or "") or bot.PENDING_MARK in (e.get("description") or "")]
    out[f["key"]+"_text"]=[e["description"] for m in ms for e in m.get("embeds",[]) if e.get("title")==f["title"]][:9]
    out["signup_posts"]=sum("알림 신청" in (e.get("title") or "") for m in ms for e in m.get("embeds",[]))
ms=api("GET",f"/channels/{bot.STICKY_CHANNEL}/messages",params={"limit":3}); out["sticky"]=ms[0]["content"]
json.dump(out,open("diag.json","w"),ensure_ascii=False,indent=1)
