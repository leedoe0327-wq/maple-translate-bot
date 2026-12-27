"""오픈소스 번역 모델(ollama)로 메이플 유저 말투 번역."""
import os
import re

import requests

URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("LLM_MODEL", "").strip()

RULES = """너는 글로벌 메이플스토리(GMS) 공지를 한국 메이플 유저에게 전하는 번역가야. 아래 영어 공지를 한국 메이플스토리 공식 공지처럼 자연스러운 존댓말로 번역해.
- 뜻을 빼거나 보태지 말 것. 숫자·채널·조건은 그대로.
- [[0]] 같은 표시는 날짜·시간·링크 자리야. 하나도 빠짐없이 한 번씩 그대로 둘 것.
- **굵게**, 줄바꿈, 목록 모양은 원문 그대로 유지.
- 직역투 금지. 영어 고유 이벤트 이름은 뜻을 지어내지 말고 영어 그대로.
- "Maplers"는 "메이플러 여러분".
- 설명이나 인사말을 덧붙이지 말고 번역문만 출력."""


def translate(text, terms, timeout=900):
    """terms: 이 글에 나온 용어 {영어: 한국어}"""
    gloss = "\n".join(f"- {en} = {ko}" for en, ko in terms.items())
    prompt = RULES + (f"\n\n반드시 이 용어로 번역:\n{gloss}" if gloss else "") + f"\n\n[영어 공지]\n{text}\n\n[한국어 번역]"
    r = requests.post(URL + "/api/chat", timeout=timeout, json={
        "model": MODEL, "stream": False, "think": False, "keep_alive": "24h",
        "messages": [{"role": "user", "content": prompt}],
        "options": {"temperature": 0.1, "num_ctx": 8192, "num_predict": 3000}})
    if r.status_code == 400 and "think" in r.text:
        r = requests.post(URL + "/api/chat", timeout=timeout, json={
            "model": MODEL, "stream": False, "keep_alive": "24h",
            "messages": [{"role": "user", "content": prompt}],
            "options": {"temperature": 0.1, "num_ctx": 8192, "num_predict": 3000}})
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code} {r.text[:120]}")
    out = r.json()["message"]["content"]
    out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
    return re.sub(r"^\[한국어 번역\]\s*", "", out)


def ready():
    """모델이 켜져 있고 내려받기가 끝났는지."""
    if not MODEL:
        return False
    try:
        r = requests.get(URL + "/api/tags", timeout=5)
        return any(m.get("name", "").startswith(MODEL) for m in r.json().get("models", []))
    except Exception:
        return False
