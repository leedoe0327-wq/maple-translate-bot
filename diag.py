# 번역 경로 시험 (디스코드에는 아무것도 안 올림)
import json, os, time, requests
T="Hi Maplers,\nWe will be performing an **Unscheduled Quanah World Maintenance** on [[0]]. Servers outside of Quanah World will **not** be affected.\nYou can find the details **[HERE]([[1]])**."
S="Translate MapleStory (GMS) announcements from English to natural Korean as a Korean MapleStory notice would read. Keep [[0]] style placeholders, markdown and line breaks exactly. Output only the translation."
out={}
tok=os.environ["GITHUB_TOKEN"]
try:
    r=requests.get("https://models.github.ai/catalog/models",headers={"Authorization":"Bearer "+tok},timeout=30); out["catalog"]=[r.status_code,[m.get("id") for m in r.json()] if r.ok else r.text[:300]]
except Exception as e: out["catalog"]=repr(e)
for m in ["openai/gpt-4.1","openai/gpt-4o","openai/gpt-4.1-mini","openai/gpt-4o-mini"]:
    try:
        t=time.time(); r=requests.post("https://models.github.ai/inference/chat/completions",headers={"Authorization":"Bearer "+tok},json={"model":m,"temperature":0.2,"messages":[{"role":"system","content":S},{"role":"user","content":T}]},timeout=90)
        out[m]=[r.status_code,round(time.time()-t,1),r.json()["choices"][0]["message"]["content"] if r.ok else r.text[:300]]
    except Exception as e: out[m]=repr(e)
for i in range(3):
    r=requests.get("https://translate.googleapis.com/translate_a/single",params={"client":"gtx","sl":"en","tl":"ko","dt":"t","q":T},timeout=30)
    out["google%d"%i]=[r.status_code,r.text[:500] if r.ok else ""]; time.sleep(5)
r=requests.get("https://api.mymemory.translated.net/get",params={"q":"We will be performing an Unscheduled Quanah World Maintenance on [[0]].","langpair":"en|ko"},timeout=30); out["mymemory"]=[r.status_code,r.text[:400]]
json.dump(out,open("diag.json","w"),ensure_ascii=False,indent=1)
