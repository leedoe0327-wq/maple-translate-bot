"""
메이플 공식 공지 번역 봇 (ALL 게임 정보 공유방)

하는 일 (GitHub Actions가 5분마다 한 번씩 실행)
  1) 「…-원본」 채널(공식 서버를 팔로우해서 글이 들어오는 곳)에 새 글이 있는지 확인
  2) 새 글을 한국어로 번역 (무료 구글 번역)
  3) 「…-번역」 채널에 알림 + 번역문 + 원본을 올림
       - 글로벌 메이플: @everyone
       - 클래식 월드: 「🔔클래식알림」 역할을 신청한 사람만
  4) 클래식 번역 채널의 알림 신청 메시지에 🔔 를 누른 사람에게 역할을 주고, 뺀 사람은 역할을 뺌

필요한 값
  DISCORD_TOKEN  (GitHub Secrets)  디스코드 봇 토큰
  TEST_MODE      "yes" 이면 각 원본 채널의 가장 최근 글 1개를 테스트로 번역해서 올림
"""

import os
import re
import sys
import time
import urllib.parse

import requests

API = "https://discord.com/api/v10"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.path.join(BASE_DIR, "state")

# 원본 채널 → 번역 채널 연결. 채널은 이름에 아래 글자가 들어 있으면 자동으로 찾음
FEEDS = [
    {
        "key": "gms",
        "source_hint": "메이플-공식공지-원본",
        "target_hint": "메이플-공식공지-번역",
        "title": "🍁 메이플 공식 공지 (한국어 번역)",
        "ping": "everyone",
    },
    {
        "key": "classic",
        "source_hint": "클래식월드-공지-원본",
        "target_hint": "클래식월드-공지-번역",
        "title": "🍄 클래식 월드 공식 공지 (한국어 번역)",
        "ping": "role",
        "role_hint": "클래식알림",
        "signup_emoji": "🔔",
    },
]

TRANSLATED_COLOR = 0xF5A623
ORIGINAL_COLOR = 0x5865F2
EMBED_TEXT_LIMIT = 3900


# ---------------------------------------------------------------- 디스코드 API
def _headers():
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        sys.exit("DISCORD_TOKEN 이 비어 있어요. GitHub Secrets 에 봇 토큰을 등록해 주세요.")
    return {
        "Authorization": f"Bot {token}",
        "User-Agent": "DiscordBot (https://github.com, 1.0) maple-translate",
        "Content-Type": "application/json",
    }


class ApiError(Exception):
    pass


def api(method, path, **kwargs):
    for _ in range(6):
        r = requests.request(method, API + path, headers=_headers(), timeout=30, **kwargs)
        if r.status_code == 429:
            wait = 1.0
            try:
                wait = float(r.json().get("retry_after", 1.0))
            except Exception:
                pass
            time.sleep(wait + 0.5)
            continue
        if r.status_code >= 400:
            raise ApiError(f"디스코드 API 오류 {r.status_code} ({method} {path}): {r.text[:300]}")
        return r.json() if r.text else None
    raise ApiError("디스코드 요청 제한에 계속 걸렸어요.")


# ---------------------------------------------------------------- 저장 상태
def _state_path(name):
    return os.path.join(STATE_DIR, name)


def load_state(name):
    try:
        with open(_state_path(name), encoding="utf-8") as f:
            return f.read().strip() or None
    except FileNotFoundError:
        return None


def save_state(name, value):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(_state_path(name), "w", encoding="utf-8") as f:
        f.write(str(value) + "\n")


# ---------------------------------------------------------------- 글 내용 꺼내기
def _with_forwarded(msg):
    """「전달」로 들어온 글은 내용이 message_snapshots 안에 들어 있음 → 같이 읽음."""
    items = [msg]
    for snap in msg.get("message_snapshots", []) or []:
        inner = snap.get("message") or {}
        if inner:
            items.append(inner)
    return items


def message_text(msg):
    return "\n\n".join(t for t in (_single_text(m) for m in _with_forwarded(msg)) if t).strip()


def message_images(msg):
    seen, unique = set(), []
    for m in _with_forwarded(msg):
        for u in _single_images(m):
            if u not in seen:
                seen.add(u)
                unique.append(u)
    return unique


def _single_text(msg):
    parts = []
    if msg.get("content"):
        parts.append(msg["content"])
    for emb in msg.get("embeds", []):
        if emb.get("title"):
            parts.append(f"**{emb['title']}**")
        if emb.get("description"):
            parts.append(emb["description"])
        for field in emb.get("fields", []):
            parts.append(f"**{field.get('name', '')}**\n{field.get('value', '')}")
        if emb.get("footer", {}).get("text"):
            parts.append(emb["footer"]["text"])
    return "\n\n".join(p for p in parts if p and p.strip()).strip()


def _single_images(msg):
    urls = []
    for att in msg.get("attachments", []):
        if (att.get("content_type") or "").startswith("image/") or re.search(
            r"\.(png|jpe?g|gif|webp)(\?|$)", att.get("url", ""), re.I
        ):
            urls.append(att["url"])
    for emb in msg.get("embeds", []):
        for key in ("image", "thumbnail"):
            url = (emb.get(key) or {}).get("url")
            if url:
                urls.append(url)
    seen, unique = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            unique.append(u)
    return unique


# ---------------------------------------------------------------- 번역 (무료)
_PROTECT = re.compile(
    r"(<t:\d+(?::[a-zA-Z])?>"
    r"|<a?:\w+:\d+>"
    r"|<[@#][!&]?\d+>"
    r"|https?://[^\s)>\]]+)"
)


def _protect(text):
    saved = []

    def repl(m):
        saved.append(m.group(0))
        return f" QZX{len(saved) - 1}QZX "

    return _PROTECT.sub(repl, text), saved


def _restore(text, saved):
    def repl(m):
        i = int(m.group(1))
        return saved[i] if i < len(saved) else m.group(0)

    return re.sub(r"\s?QZX\s?(\d+)\s?QZX\s?", repl, text)


def _chunks(text, size):
    out, buf = [], ""
    for line in text.split("\n"):
        while len(line) > size:
            if buf:
                out.append(buf)
                buf = ""
            out.append(line[:size])
            line = line[size:]
        if len(buf) + len(line) + 1 > size:
            out.append(buf)
            buf = line
        else:
            buf = f"{buf}\n{line}" if buf else line
    if buf:
        out.append(buf)
    return out


def translate_ko(text):
    if not text.strip():
        return ""
    protected, saved = _protect(text)
    pieces = []
    for chunk in _chunks(protected, 1800):
        r = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": "ko", "dt": "t", "q": chunk},
            timeout=30,
        )
        r.raise_for_status()
        data = r.json()
        pieces.append("".join(seg[0] for seg in data[0] if seg and seg[0]))
        time.sleep(0.3)
    return _restore("\n".join(pieces), saved)


# ---------------------------------------------------------------- 서버 정보 찾기
def load_guild_layout():
    """봇이 들어가 있는 서버들의 채널·역할 목록."""
    layout = []
    for guild in api("GET", "/users/@me/guilds"):
        layout.append({
            "id": guild["id"],
            "channels": api("GET", f"/guilds/{guild['id']}/channels"),
            "roles": api("GET", f"/guilds/{guild['id']}/roles"),
        })
    return layout


def resolve_feed(feed, layout):
    for g in layout:
        src = next((c["id"] for c in g["channels"] if feed["source_hint"] in c.get("name", "")), None)
        dst = next((c["id"] for c in g["channels"] if feed["target_hint"] in c.get("name", "")), None)
        if src and dst:
            role = None
            if feed.get("role_hint"):
                role = next((r["id"] for r in g["roles"] if feed["role_hint"] in r.get("name", "")), None)
            return {"guild": g["id"], "src": src, "dst": dst, "role": role}
    return None


# ---------------------------------------------------------------- 올리기
def send_embeds(channel_id, title, text, color, ping=None, images=None, url=None):
    chunks = _chunks(text, EMBED_TEXT_LIMIT) or [" "]
    images = images or []
    for i, chunk in enumerate(chunks):
        embed = {"description": chunk, "color": color}
        if i == 0:
            embed["title"] = title
            if url:
                embed["url"] = url
        if i == len(chunks) - 1 and images:
            embed["image"] = {"url": images[0]}
        payload = {"embeds": [embed], "allowed_mentions": {"parse": []}}
        if ping and i == 0:
            payload["content"], payload["allowed_mentions"] = ping
        api("POST", f"/channels/{channel_id}/messages", json=payload)
    for extra in images[1:4]:
        api("POST", f"/channels/{channel_id}/messages",
            json={"content": extra, "allowed_mentions": {"parse": []}})


def ping_for(feed, ids):
    if feed["ping"] == "everyone":
        return ("@everyone", {"parse": ["everyone"]})
    if feed["ping"] == "role" and ids.get("role"):
        return (f"<@&{ids['role']}>", {"parse": [], "roles": [ids["role"]]})
    return None


def relay(msg, feed, ids):
    original = message_text(msg)
    images = message_images(msg)
    if not original and not images:
        return
    jump = f"https://discord.com/channels/{ids['guild']}/{ids['src']}/{msg['id']}"
    try:
        translated = translate_ko(original) if original else ""
    except Exception as e:
        translated = f"(번역 서비스 오류로 이번 글은 번역하지 못했어요: {e})"

    send_embeds(ids["dst"], feed["title"], translated or "(본문 없음 · 이미지 공지)",
                TRANSLATED_COLOR, ping=ping_for(feed, ids), images=images)
    send_embeds(ids["dst"], "📄 원본 (공식 디스코드 그대로)", original or "(본문 없음)",
                ORIGINAL_COLOR, url=jump)


def process_feed(feed, ids, test_mode):
    state = f"last_id_{feed['key']}.txt"

    if test_mode:
        latest = api("GET", f"/channels/{ids['src']}/messages", params={"limit": 1})
        if latest:
            relay(latest[0], feed, ids)
            if not load_state(state):
                save_state(state, latest[0]["id"])
            print(f"[{feed['key']}] 테스트 게시 완료")
        else:
            print(f"[{feed['key']}] 원본 채널에 아직 글이 없어요")
        return

    last_id = load_state(state)
    if not last_id:
        latest = api("GET", f"/channels/{ids['src']}/messages", params={"limit": 1})
        save_state(state, latest[0]["id"] if latest else "0")
        print(f"[{feed['key']}] 처음 실행: 기준점만 저장 (다음 공지부터 자동 게시)")
        return

    new = api("GET", f"/channels/{ids['src']}/messages", params={"after": last_id, "limit": 50})
    new.sort(key=lambda m: int(m["id"]))
    for msg in new:
        relay(msg, feed, ids)
        save_state(state, msg["id"])
        time.sleep(1)
    print(f"[{feed['key']}] 새 공지 {len(new)}개 처리")


# ---------------------------------------------------------------- 알림 신청 (🔔 반응 → 역할)
def sync_signup(feed, ids):
    if feed["ping"] != "role":
        return
    if not ids.get("role"):
        print(f"[{feed['key']}] '{feed['role_hint']}' 역할이 없어서 알림 신청 기능을 건너뜀")
        return

    emoji = feed["signup_emoji"]
    state = f"signup_msg_{feed['key']}.txt"
    msg_id = load_state(state)

    # 안내 메시지가 없거나 지워졌으면 새로 올림
    exists = False
    if msg_id:
        try:
            api("GET", f"/channels/{ids['dst']}/messages/{msg_id}")
            exists = True
        except ApiError:
            exists = False
    if not exists:
        sent = api("POST", f"/channels/{ids['dst']}/messages", json={
            "embeds": [{
                "title": f"{emoji} 클래식 월드 소식 알림 신청",
                "description": (
                    f"클래식 월드 공지가 올라올 때 알림을 받고 싶으면 아래 {emoji} 를 눌러주세요.\n"
                    f"그만 받고 싶으면 {emoji} 를 한 번 더 눌러 취소하면 돼요.\n"
                    "※ 적용까지 몇 분 걸릴 수 있어요."
                ),
                "color": TRANSLATED_COLOR,
            }],
            "allowed_mentions": {"parse": []},
        })
        msg_id = sent["id"]
        save_state(state, msg_id)
        api("PUT", f"/channels/{ids['dst']}/messages/{msg_id}/reactions/"
                   f"{urllib.parse.quote(emoji)}/@me")
        try:
            api("PUT", f"/channels/{ids['dst']}/pins/{msg_id}")
        except ApiError:
            pass

    # 🔔 누른 사람 목록
    me = api("GET", "/users/@me")["id"]
    wanted, after = set(), None
    while True:
        params = {"limit": 100}
        if after:
            params["after"] = after
        users = api("GET", f"/channels/{ids['dst']}/messages/{msg_id}/reactions/"
                           f"{urllib.parse.quote(emoji)}", params=params)
        for u in users:
            if u["id"] != me and not u.get("bot"):
                wanted.add(u["id"])
        if len(users) < 100:
            break
        after = users[-1]["id"]

    # 지금 역할을 가진 사람 목록
    have, after = set(), "0"
    while True:
        members = api("GET", f"/guilds/{ids['guild']}/members", params={"limit": 1000, "after": after})
        for m in members:
            if ids["role"] in m.get("roles", []):
                have.add(m["user"]["id"])
        if len(members) < 1000:
            break
        after = members[-1]["user"]["id"]

    for uid in wanted - have:
        api("PUT", f"/guilds/{ids['guild']}/members/{uid}/roles/{ids['role']}")
        time.sleep(0.5)
    for uid in have - wanted:
        api("DELETE", f"/guilds/{ids['guild']}/members/{uid}/roles/{ids['role']}")
        time.sleep(0.5)
    print(f"[{feed['key']}] 알림 신청자 {len(wanted)}명 (추가 {len(wanted - have)}, 해제 {len(have - wanted)})")


def main():
    test_mode = os.environ.get("TEST_MODE", "").strip().lower() in ("yes", "y", "true", "1")
    layout = load_guild_layout()
    problems = []
    for feed in FEEDS:
        ids = resolve_feed(feed, layout)
        if not ids:
            problems.append(f"[{feed['key']}] '{feed['source_hint']}' / '{feed['target_hint']}' 채널을 못 찾음")
            continue
        try:
            process_feed(feed, ids, test_mode)
        except Exception as e:
            problems.append(f"[{feed['key']}] 공지 처리 실패: {e}")
        try:
            sync_signup(feed, ids)
        except Exception as e:
            problems.append(f"[{feed['key']}] 알림 신청 처리 실패: {e}")
    if problems:
        print("\n".join(problems))
        sys.exit(1)


if __name__ == "__main__":
    main()
