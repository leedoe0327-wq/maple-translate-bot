# 1회성: 지난 번역 글을 새 모델 번역으로 교체 (수정이라 알림 없음). 봇과 똑같은 준비 방식 사용
import json,re,time,bot
out={"log":[]}; t0=time.time()
while not bot.llm.ready() and time.time()-t0<420: time.sleep(5)
out["ready"]=round(time.time()-t0); lay=bot.load_guild_layout()
if not bot.llm.ready(): json.dump(out,open('out.json','w')); raise SystemExit('모델 안 켜짐')
for f in bot.FEEDS:
    ids=bot.resolve_feed(f,lay); pat=re.compile(rf"/channels/{ids['guild']}/{ids['src']}/(\d+)")
    for m in bot.api("GET",f"/channels/{ids['dst']}/messages",params={"limit":100}):
        e=(m.get("embeds") or [{}])[0]; hit=pat.search(e.get("url") or "")
        if e.get("title")!=f["title"] or not hit: continue
        if not re.search(r"(?<!\()<?https?://|예기치|예정된|인내심", e.get("description") or ""): continue
        s=time.time()
        try:
            src=bot.api("GET",f"/channels/{ids['src']}/messages/{hit.group(1)}")
            if not bot.message_text(src): continue
            bot.rewrite(m,hit.group(1),f,ids,src=src,engine=bot._translate_llm)
            new=bot.api("GET",f"/channels/{ids['dst']}/messages/{m['id']}")["embeds"][0]["description"]
            out["log"].append([f["key"],round(time.time()-s),"ok",new])
        except Exception as x: out["log"].append([f["key"],round(time.time()-s),str(x)[:200],bot.message_text(src)[:80]])
        json.dump(out,open("out.json","w"),ensure_ascii=False,indent=1)
