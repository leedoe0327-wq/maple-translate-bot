# 읽기 전용 점검: 공지 채널의 최근 글(공개 공지)과 봇 권한만 출력
import json, bot
api=bot.api
lay=bot.load_guild_layout()
me=api("GET","/users/@me")["id"]
out={}
for f in bot.FEEDS:
    ids=bot.resolve_feed(f,lay); out[f["key"]]={"ids":bool(ids),"role":bool(ids and ids.get("role"))}
    if not ids: continue
    for k in ("src","dst"):
        ms=api("GET",f"/channels/{ids[k]}/messages",params={"limit":60})
        out[f["key"]][k]=[{"id":m["id"],"t":m["timestamp"][:19],"ed":m.get("edited_timestamp"),"type":m["type"],"flags":m.get("flags"),"me":m["author"]["id"]==me,"content":m.get("content") if (k=="src" or m["author"]["id"]==me) else "(other)","embeds":[{x:e.get(x) for x in ("title","description","url","type","fields","footer") if e.get(x)} for e in m.get("embeds",[])] if (k=="src" or m["author"]["id"]==me) else [],"img":len(bot.message_images(m)),"snap":len(m.get("message_snapshots") or []),"comp":len(m.get("components") or [])} for m in ms]
ch=bot.STICKY_CHANNEL
try:
    ms=api("GET",f"/channels/{ch}/messages",params={"limit":30})
    out["sticky"]=[{"t":m["timestamp"][:19],"me":m["author"]["id"]==me,"bot":bool(m["author"].get("bot")),"start":m["content"][:25] if (m["author"].get("bot") or m["content"].startswith("!!")) else "(user)"} for m in ms]
except Exception as e: out["sticky"]=str(e)
json.dump(out,open("diag.json","w"),ensure_ascii=False,indent=1)
