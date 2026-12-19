"""
메이플 공식 공지 번역 봇 (ALL 게임 정보 공유방)

하는 일 (Oracle VM 상시 데몬 또는 GitHub Actions에서 20초마다 확인)
  1) 「…-원본」 채널(공식 서버를 팔로우해서 글이 들어오는 곳)에 새 글이 있는지 확인
  2) 새 글을 한국어로 번역 (무료 구글 번역)
  3) 「…-번역」 채널에 알림 + 번역문 + 원본을 올림
       - 글로벌 메이플: @everyone
       - 클래식 월드: 「🔔클래식알림」 역할을 신청한 사람만
  · 점검·이벤트·캐시샵 시간은 모두 한국시간으로 바꿔서 번역문 맨 위에 요약
  4) 클래식 번역 채널의 알림 신청 메시지에 🔔 를 누른 사람에게 역할을 주고, 뺀 사람은 역할을 뺌

필요한 값
  DISCORD_TOKEN  (GitHub Secrets)  디스코드 봇 토큰
  TEST_MODE      "yes" 이면 각 원본 채널의 가장 최근 글 1개를 테스트로 번역해서 올림
  LOOP_MINUTES   0보다 크면 그 시간(분) 동안 켜진 채로 확인 (GitHub Actions용)
  DAEMON         "1" 이면 끝없이 켜진 채로 확인 (Oracle VM systemd용, SIGTERM/SIGINT로 안전 종료)
  POLL_SECONDS   확인 간격(초), 기본 20
  STICKY_CHANNEL 노래신청 사용법을 맨 아래에 유지할 채널 ID ("" 또는 off 면 끔)
"""

import os
import re
import signal
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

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


# ---------------------------------------------------------------- 한국시간 변환
KST = ZoneInfo("Asia/Seoul")
_WEEK = "월화수목금토일"
_TZ = {
    "PST": "America/Los_Angeles", "PDT": "America/Los_Angeles", "PT": "America/Los_Angeles",
    "EST": "America/New_York", "EDT": "America/New_York", "ET": "America/New_York",
    "UTC": "UTC", "GMT": "UTC",
}
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_TIME = r"(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?"
_PLAIN_TIME = re.compile(
    r"(?:" + _TIME + r"\s*(?:-|–|—|to|~)\s*)?" + _TIME
    + r"\s*\(?\s*(PST|PDT|PT|EST|EDT|ET|UTC|GMT)\b",
    re.IGNORECASE,
)
_DATE = re.compile(
    r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(\d{4}))?",
    re.IGNORECASE,
)


def kst_text(dt):
    """datetime → '12월 17일(목) 오후 10:00' (한국시간)."""
    k = dt.astimezone(KST)
    ampm = "오전" if k.hour < 12 else "오후"
    h = k.hour % 12 or 12
    return f"{k.month}월 {k.day}일({_WEEK[k.weekday()]}) {ampm} {h}:{k.minute:02d}"


def _to24(h, mi, ap):
    if not ap:  # 24시간제 (17:00 UTC)
        return int(h) % 24, int(mi or 0)
    h = int(h) % 12
    if ap.lower().startswith("p"):
        h += 12
    return h, int(mi or 0)


def _mkdate(m, year):
    try:
        return datetime(int(m.group(3)) if m.group(3) else year,
                        _MONTHS[m.group(1).lower()[:3]], int(m.group(2)))
    except ValueError:
        return None


def _find_date(before, tz):
    """시간 앞쪽 글에서 가장 가까운 날짜를 찾음.
    'Dec 18 - Dec 31, 2026' 같은 기간이면 (시작날짜, 끝날짜)."""
    window = before[-200:]
    found = list(_DATE.finditer(window))
    if not found:
        return None, None
    last = found[-1]
    year = int(last.group(3)) if last.group(3) else datetime.now(tz).year
    end = _mkdate(last, year)
    if len(found) >= 2 and re.fullmatch(r"\s*(-|–|—|to|~|through)\s*",
                                        window[found[-2].end():last.start()], re.I):
        return _mkdate(found[-2], year), end
    return end, end


def plain_time_notes(text):
    """영어 본문 속 'PST' 같은 시간 표기를 찾아 한국시간 설명으로 바꿔 줌.
    돌려주는 값: [(시작, 끝, 원래글+한국시간 설명, 요약용 한국시간)]"""
    out = []
    for m in _PLAIN_TIME.finditer(text):
        if not m.group(5) and not m.group(6):
            continue  # 'December 17 PST' 처럼 시각이 아닌 숫자는 건너뜀
        if m.group(1) and not m.group(2) and not m.group(3):
            continue
        tz = ZoneInfo(_TZ[m.group(7).upper()])
        date, end_date = _find_date(text[: m.start()], tz)
        today = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
        times = []
        if m.group(1):
            times.append(_to24(m.group(1), m.group(2), m.group(3)))
        times.append(_to24(m.group(4), m.group(5), m.group(6)))
        if len(times) == 2:
            bases = [date or today, end_date or date or today]
        else:
            bases = [end_date or today]
        dts = [b.replace(hour=h, minute=mi, tzinfo=tz) for b, (h, mi) in zip(bases, times)]
        if len(dts) == 2 and dts[1] <= dts[0]:
            dts[1] += timedelta(days=1)
        if date:
            ko = " ~ ".join(kst_text(d) for d in dts)
        else:  # 날짜가 없으면 시각만, 날짜가 바뀌면 표시
            parts = []
            for d in dts:
                k = d.astimezone(KST)
                shift = (k.date() - d.date()).days
                ampm = "오전" if k.hour < 12 else "오후"
                parts.append(f"{ampm} {k.hour % 12 or 12}:{k.minute:02d}"
                             + (" (한국은 다음날)" if shift > 0 else ""))
            ko = " ~ ".join(parts)
        out.append((m.start(), m.end(), f"{m.group(0)} (🇰🇷 한국시간 {ko})", ko))
    return out


def discord_ts_kst(token):
    """'<t:1797...:F>' → '12월 17일(목) 오후 10:00'"""
    m = re.match(r"<t:(\d+)", token)
    return kst_text(datetime.fromtimestamp(int(m.group(1)), tz=timezone.utc)) if m else None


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
    """번역문 + 한국시간 요약 줄. 디스코드 시간 표시(<t:…>)와
    'PST' 같은 시간 표기는 모두 한국시간 글자로 바꿔서 넣음."""
    if not text.strip():
        return ""
    # 1) 'PST' 같은 글자 시간 → 원문 + 한국시간 설명 (번역기가 못 건드리게 보호)
    notes = plain_time_notes(text)
    for idx in range(len(notes) - 1, -1, -1):
        start, end = notes[idx][0], notes[idx][1]
        text = text[:start] + f"@@KST{idx}@@" + text[end:]
    pre_saved = [n[2] for n in notes]
    kst_summary = [n[3] for n in notes]
    protected, saved = _protect(text)
    for i, rep in enumerate(pre_saved):
        protected = protected.replace(f"@@KST{i}@@", f" QZX{len(saved)}QZX ")
        saved.append(rep)
    # 2) 디스코드 시간 표시 → 한국시간 글자
    for i, tok in enumerate(saved):
        ko = discord_ts_kst(tok) if tok.startswith("<t:") else None
        if ko:
            saved[i] = f"**{ko}** (한국시간)"
            kst_summary.append(ko)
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
    body = _restore("\n".join(pieces), saved)
    if kst_summary:
        uniq = list(dict.fromkeys(kst_summary))
        body = "🕐 **한국시간 기준: " + " / ".join(uniq) + "**\n\n" + body
    return body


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
        # 공식 서버 전용 역할(@News 등)은 우리 서버에선 「알 수 없는 역할」로 보여서 지움
        translated = re.sub(r"[ \t]*<@&\d+>", "", translated)
        translated = re.sub(r"\n{3,}", "\n\n", translated).strip()
    except Exception as e:
        translated = f"(번역 서비스 오류로 이번 글은 번역하지 못했어요: {e})"

    send_embeds(ids["dst"], feed["title"], translated or "(본문 없음 · 이미지 공지)",
                TRANSLATED_COLOR, ping=ping_for(feed, ids), images=images)
    send_embeds(ids["dst"], "📄 원본 (공식 디스코드 그대로)", original or "(본문 없음)",
                ORIGINAL_COLOR, url=jump)


_CHECKED_DST = set()


def last_posted_source_id(ids):
    """번역 채널 최근 글의 「원본」 링크에서 마지막으로 처리한 원본 글 번호를 찾음."""
    pat = re.compile(rf"/channels/{ids['guild']}/{ids['src']}/(\d+)")
    best = None
    for m in api("GET", f"/channels/{ids['dst']}/messages", params={"limit": 50}) or []:
        for e in m.get("embeds", []):
            hit = pat.search(e.get("url", "") or "")
            if hit and (best is None or int(hit.group(1)) > int(best)):
                best = hit.group(1)
    return best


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
    if feed["key"] not in _CHECKED_DST:
        # 실행이 중간에 끊겨 저장이 안 됐어도, 번역 채널에 이미 올린 글은 다시 올리지 않음
        _CHECKED_DST.add(feed["key"])
        posted = last_posted_source_id(ids)
        if posted and (not last_id or int(posted) > int(last_id)):
            last_id = posted
            save_state(state, posted)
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
    if new:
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


# ── 🎶노래신청 사용법: 항상 채팅 맨 아래에 보이게 (스티키) ──
STICKY_CHANNEL = os.environ.get("STICKY_CHANNEL", "1583096256631152712").strip()
if STICKY_CHANNEL.lower() in ("0", "off", "no", "false", "none"):
    STICKY_CHANNEL = ""
STICKY_MARK = "📌 **노래 듣는 법 (초간단)**"
STICKY_TEXT = (
    STICKY_MARK + "\n"
    "1️⃣ 🔊음악듣기 방에 들어가기\n"
    "2️⃣ 여기에 `!!p 노래제목` 치기 → 유튜브에서 찾아서 틀어줘요 (예: `!!p 양아지 니아`)\n"
    "3️⃣ 지금 노래 끄고 다음 곡 바로: `!!fi`\n"
    "🔁 반복 켜기/끄기: `!!repeat on` / `!!repeat off`"
)
_sticky = {"me": None, "id": None}


def keep_sticky():
    if not STICKY_CHANNEL:
        return
    if _sticky["me"] is None:
        _sticky["me"] = api("GET", "/users/@me")["id"]
    msgs = api("GET", f"/channels/{STICKY_CHANNEL}/messages", params={"limit": 50}) or []
    mine = [m for m in msgs if m["author"]["id"] == _sticky["me"]
            and m.get("content", "").startswith(STICKY_MARK)]
    if msgs and mine and msgs[0]["id"] == mine[0]["id"] and len(mine) == 1:
        _sticky["id"] = mine[0]["id"]
        return  # 이미 맨 아래에 있음
    for m in mine:  # 위로 밀려난 사용법은 지우고
        api("DELETE", f"/channels/{STICKY_CHANNEL}/messages/{m['id']}")
        time.sleep(0.5)
    new = api("POST", f"/channels/{STICKY_CHANNEL}/messages",
              json={"content": STICKY_TEXT, "flags": 4096,  # 알림 없이
                    "allowed_mentions": {"parse": []}})
    _sticky["id"] = new["id"]


def run_once(layout, test_mode, do_signup):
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
        if do_signup:
            try:
                sync_signup(feed, ids)
            except Exception as e:
                problems.append(f"[{feed['key']}] 알림 신청 처리 실패: {e}")
    return problems


# ---------------------------------------------------------------- 켜진 채로 돌리기
_stop = {"flag": False}


def _on_signal(signum, _frame):
    if not _stop["flag"]:
        print(f"[{time.strftime('%H:%M:%S')}] 종료 신호({signal.Signals(signum).name}) 받음 → 이번 차례 끝나면 멈춤")
    _stop["flag"] = True


def _nap(seconds):
    """seconds 동안 쉬되, 종료 신호가 오면 바로 깸."""
    end = time.time() + seconds
    while not _stop["flag"] and time.time() < end:
        time.sleep(min(1.0, max(0.0, end - time.time())))


def _backoff(fails, base):
    """실패가 이어질수록 기다리는 시간을 늘림 (최대 60초)."""
    return min(60.0, base * (2 ** max(0, fails - 1))) if fails else 0.0


def _log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def run_loop(poll, deadline=None):
    """poll 초마다 확인. deadline=None 이면 종료 신호가 올 때까지 계속.
    마지막 차례의 문제 목록을 돌려줌 (사용법 고정 오류는 포함하지 않음)."""
    layout, layout_at, signup_at, problems = None, 0.0, 0.0, []
    fails, sticky_fails, sticky_next = 0, 0, 0.0
    while not _stop["flag"] and (deadline is None or time.time() < deadline):
        started = time.time()
        try:
            if layout is None or started - layout_at > 600:  # 채널 목록은 10분마다 새로
                layout, layout_at = load_guild_layout(), started
            do_signup = started - signup_at > 120  # 🔔 신청 반영은 2분마다
            if do_signup:
                signup_at = started
            problems = run_once(layout, False, do_signup)
            if problems:
                fails += 1
                _log("\n".join(problems))
            else:
                fails = 0
        except Exception as e:  # 잠깐 끊겨도 멈추지 않고 다음 차례에 다시 시도
            fails += 1
            problems = [f"확인 중 오류: {e}"]
            _log(problems[0])
            layout = None

        # 노래신청 사용법 고정: 실패해도 공지 번역에는 영향 없음 (따로 쉬었다가 다시 시도)
        if STICKY_CHANNEL and not _stop["flag"] and time.time() >= sticky_next:
            try:
                keep_sticky()
                sticky_fails = 0
            except Exception as e:
                sticky_fails += 1
                wait = _backoff(sticky_fails, 5)
                sticky_next = time.time() + wait
                _log(f"노래신청 사용법 고정 실패 ({sticky_fails}번째, {wait:.0f}초 뒤 다시): {e}")

        wait = max(1.0, poll - (time.time() - started))
        if fails:
            wait = max(wait, _backoff(fails, 5))
        _nap(wait)
    return problems


def main():
    test_mode = os.environ.get("TEST_MODE", "").strip().lower() in ("yes", "y", "true", "1")
    daemon = os.environ.get("DAEMON", "").strip().lower() in ("1", "yes", "y", "true")
    try:
        loop_minutes = float(os.environ.get("LOOP_MINUTES", "0") or 0)
    except ValueError:
        loop_minutes = 0
    poll = int(os.environ.get("POLL_SECONDS", "20") or 20)

    if test_mode or (loop_minutes <= 0 and not daemon):  # 한 번만 확인
        problems = run_once(load_guild_layout(), test_mode, True)
        if problems:
            print("\n".join(problems))
            sys.exit(1)
        return

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    if daemon:  # Oracle VM 상시 실행: 끝없이 돌고, 오류는 로그만 남김
        _log(f"상시 모드 시작: {poll}초마다 확인 (사용법 고정 채널: {STICKY_CHANNEL or '끔'})")
        run_loop(poll, None)
        _log("상시 모드 종료")
        return

    # GitHub Actions: 정해진 시간 동안 켜진 채로 poll 초마다 확인
    print(f"{loop_minutes:g}분 동안 {poll}초마다 확인합니다", flush=True)
    problems = run_loop(poll, time.time() + loop_minutes * 60)
    if problems:
        sys.exit(1)


if __name__ == "__main__":
    main()
