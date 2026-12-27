# 용어집 미리보기 (게시 안 함)
import json,bot
api=bot.api; lay=bot.load_guild_layout(); out=[]
X=["Hard Lotus and Verus Hilla now drop more Sol Erda Fragments. Star Force cost is reduced by 30% during Sunny Sunday.","Fixed an issue where Night Lord and Dawn Warrior Origin Skills dealt less Final Damage than intended.","Legion Coins and Arcane Symbols can be obtained by defeating the Black Mage. Use Bonus Potential cubes to reroll.","Create a Hyper Burning character and receive an Eternal Rebirth Flame, 100 Spell Traces and 500,000,000 mesos."]
T=[(None,x) for x in X]
for f in bot.FEEDS:
    ids=bot.resolve_feed(f,lay)
    T+=[(m["id"],bot.message_text(m)) for m in api("GET",f"/channels/{ids['src']}/messages",params={"limit":50}) if m["type"]==0 and bot.message_text(m)]
for i,(mid,t) in enumerate(T):
    r=[mid]
    for name in ("google","backup") if i<6 else ("google",):
        bot._google_rest["until"]=0 if name=="google" else 9e18
        try: r.append(bot.translate_ko(t,bot._sent_at(mid) if mid else None))
        except Exception as e: r.append("ERR "+str(e))
    out.append(r)
json.dump(out,open("diag.json","w"),ensure_ascii=False,indent=1)
