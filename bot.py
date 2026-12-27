"""
메이플 공식 공지 번역 봇 (ALL 게임 정보 공유방)

하는 일 (Oracle VM 상시 데몬 또는 GitHub Actions에서 3초마다 확인)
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
  POLL_SECONDS   확인 간격(초), 기본 3
  STICKY_CHANNEL 노래신청 사용법을 맨 아래에 유지할 채널 ID ("" 또는 off 면 끔)
"""

import html
import os
import queue
import re
import signal
import sys
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

import llm
from terms import NAMES, TERMS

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
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


def api(method, path, **kwargs):
    if method == "POST" and path.endswith("/messages") and "json" in kwargs:
        # 응답만 끊긴 경우 다시 보내도 디스코드가 같은 글을 두 번 올리지 않음
        kwargs["json"] = {**kwargs["json"], "nonce": uuid.uuid4().hex[:24], "enforce_nonce": True}
    error = None
    for attempt in range(6):
        try:
            r = requests.request(method, API + path, headers=_headers(), timeout=30, **kwargs)
        except requests.RequestException as e:
            error = ApiError(f"디스코드 연결 오류 ({method} {path}): {type(e).__name__}")
            if attempt >= 3:
                break
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 429:
            wait = 1.0
            try:
                wait = float(r.json().get("retry_after", 1.0))
            except Exception:
                pass
            error = ApiError("디스코드 요청 제한에 계속 걸렸어요.", 429)
            time.sleep(wait + 0.5)
            continue
        if r.status_code >= 500 and attempt < 3:
            error = ApiError(f"디스코드 서버 오류 {r.status_code} ({method} {path})", r.status_code)
            time.sleep(2 ** attempt)
            continue
        if r.status_code >= 400:
            raise ApiError(f"디스코드 API 오류 {r.status_code} ({method} {path}): {r.text[:300]}", r.status_code)
        return r.json() if r.text else None
    raise error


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


def _is_preview(emb, msg):
    """본문 속 링크에 디스코드가 자동으로 붙인 미리보기 카드인지."""
    return bool(msg.get("content")) and emb.get("type") in ("link", "article", "video", "gifv", "image")


def _single_text(msg):
    parts = []
    if msg.get("content"):
        parts.append(msg["content"])
    for emb in msg.get("embeds", []):
        if _is_preview(emb, msg):
            continue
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
        if _is_preview(emb, msg) and emb.get("type") != "image":
            continue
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
    "PACIFIC": "America/Los_Angeles",
    "EST": "America/New_York", "EDT": "America/New_York", "ET": "America/New_York",
    "CET": "Europe/Paris", "CEST": "Europe/Paris", "AEDT": "Australia/Sydney", "AEST": "Australia/Sydney",
    "UTC": "UTC", "GMT": "UTC",
}
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_MON = (r"(?:january|february|march|april|may|june|july|august|september|october|november|december"
        r"|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\b\.?")
_S = r"[ \t]*"
_D = (r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?,?[ \t]+)?"
      + _MON + r"[ \t]+\d{1,2}(?:st|nd|rd|th)?(?!\d|:)(?:,?[ \t]*20\d\d)?")
_T = r"(?:\d{1,2}:\d{2}" + _S + r"(?:[ap]\.?m\b\.?)?|\d{1,2}" + _S + r"[ap]\.?m\b\.?)"
_Z = (r"\(?" + _S + r"(?:PST|PDT|PT|Pacific(?:[ \t]+Time)?|EST|EDT|ET|CEST|CET|AEDT|AEST|UTC|GMT)\b"
      r"(?:" + _S + r"[-+]" + _S + r"\d{1,2}(?!\d|:))?(?:" + _S + r"\(" + _S
      + r"(?:UTC|GMT)" + _S + r"[-+]?" + _S + r"\d{1,2}" + _S + r"\))?" + _S + r"\)?")
_DASH = _S + r"(?:-|–|—|~|to|until|through)" + _S
_GAP = _S + r"(?:,|at|@|from)?" + _S
_TIME_EXPR = re.compile(
    r"(?<![\w:])(?:"
    # 'PST (UTC -8): 5:00 AM - 10:00 AM' 처럼 시간대가 앞에 오는 표기
    rf"(?P<z0>{_Z}){_S}:{_S}(?:(?P<d0>{_D}){_GAP})?(?P<t0>{_T})(?:{_DASH}(?:(?P<e0>{_D}){_GAP})?(?P<u0>{_T}))?(?!{_S}(?:PST|PDT|PT|EST|EDT|ET|UTC|GMT)\b)"
    # 'December 8, 4:00 PM PT – December 23, 12:00 PM PT', '5:00 - 10:00 AM PST'
    rf"|(?:(?P<d1>{_D}){_GAP})?(?P<t1>{_T}|\d{{1,2}}(?={_DASH}\d{{1,2}}(?::\d\d)?{_S}[ap]\.?m))(?:{_S}(?P<z1>{_Z}))?"
    rf"{_DASH}(?:(?P<e1>{_D}){_GAP})?(?P<u1>{_T}){_S}(?P<y1>{_Z})(?:{_S}(?:on|,){_S}(?P<f1>{_D}))?"
    # 'December 17 at 5:00 AM PST', '12:00 PM PST on December 23'
    rf"|(?:(?P<d2>{_D}){_GAP})?(?P<t2>{_T}){_S}(?P<z2>{_Z})(?:{_S}(?:on|,){_S}(?P<f2>{_D}))?"
    r")", re.IGNORECASE)
_RANGE_HEAD = re.compile(rf"({_D}){_DASH}$", re.IGNORECASE)
_DATE = re.compile(rf"(?P<m>{_MON})[ \t]+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?!\d|:)(?:,?[ \t]*(?P<y>20\d\d))?",
                   re.IGNORECASE)


def kst_text(dt, with_date=True):
    """datetime → '12월 17일(목) 오후 10:00' (한국시간)."""
    k = dt.astimezone(KST)
    t = f"{'오전' if k.hour < 12 else '오후'} {k.hour % 12 or 12}:{k.minute:02d}"
    return f"{k.month}월 {k.day}일({_WEEK[k.weekday()]}) {t}" if with_date else t


def kst_range(a, b):
    same = a.astimezone(KST).date() == b.astimezone(KST).date()
    return f"{kst_text(a)} ~ {kst_text(b, with_date=not same)}"


def _tz(z):
    """'PST' / 'UTC-8' → 시간대"""
    z = z.strip(" \t()").upper()
    m = re.match(r"(?:UTC|GMT)\s*([-+])\s*(\d{1,2})", z)
    if m:
        return timezone(timedelta(hours=int(m.group(2)) * (1 if m.group(1) == "+" else -1)))
    return ZoneInfo(_TZ[re.match(r"[A-Z]+", z).group(0)])


def _clock(t, ap_hint=""):
    m = re.match(r"(\d{1,2})(?::(\d{2}))?\s*([ap])?", t.strip(), re.I)
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or ap_hint or "").lower()
    if ap:
        h = h % 12 + (12 if ap == "p" else 0)
    if h > 24 or mi > 59:
        raise ValueError(t)
    return h % 24, mi


def _ap(t):
    m = re.search(r"([ap])\.?m", t, re.I)
    return m.group(1) if m else ""


def _date(text, now):
    """'December 17, 2026' → 날짜. 연도가 없으면 공지 날짜에서 가장 가까운 해 (12월에 나온 1월 공지 = 내년)."""
    m = _DATE.search(text or "")
    if not m:
        return None
    mon, day = _MONTHS[m.group("m").lower()[:3]], int(m.group("d"))
    years = [int(m.group("y"))] if m.group("y") else [now.year - 1, now.year, now.year + 1]
    out = []
    for y in years:
        try:
            out.append(datetime(y, mon, day))
        except ValueError:
            pass
    base = now.replace(tzinfo=None)
    return min(out, key=lambda d: abs(d - base)) if out else None


def plain_time_notes(text, now=None):
    """본문 속 'PST' 같은 시간 표기를 찾아 한국시간으로 바꿔 줌. [(시작, 끝, 한국시간)]"""
    now = now or datetime.now(timezone.utc)
    out = []
    for m in _TIME_EXPR.finditer(text):
        g = m.groupdict()
        try:
            if g["t0"]:
                z1 = z2 = g["z0"]
                d1, t1, d2, t2 = g["d0"], g["t0"], g["e0"], g["u0"]
            elif g["t1"]:
                z1, z2 = g["z1"] or g["y1"], g["y1"]
                d1, t1, d2, t2 = g["d1"] or g["f1"], g["t1"], g["e1"], g["u1"]
            else:
                z1 = z2 = g["z2"]
                d1, t1, d2, t2 = g["d2"] or g["f2"], g["t2"], None, None
            tz1, tz2 = _tz(z1), _tz(z2)
            date1 = _date(d1, now.astimezone(tz1))
            if not date1:  # 바로 앞 200자 안의 날짜 ('Dec 18 - Dec 31' 이면 시작·끝)
                window = text[max(0, m.start() - 200):m.start()]
                found = list(_DATE.finditer(window))
                if found:
                    date1 = _date(found[-1].group(0), now.astimezone(tz1))
                    if t2 and not d2 and len(found) >= 2 and re.fullmatch(
                            _DASH, window[found[-2].end():found[-1].start()], re.I):
                        d2 = found[-1].group(0)
                        date1 = _date(found[-2].group(0), now.astimezone(tz1))
            begin = m.start()
            if d1 and t2 and not d2:  # 'Dec 18 - Dec 31, 2026 5:00 AM - 4:00 PM PST'
                pre = _RANGE_HEAD.search(text[:begin])
                if pre:
                    d2, date1, begin = d1, _date(pre.group(1), now.astimezone(tz1)), pre.start(1)
            known = bool(date1)
            base = date1 or now.astimezone(tz1).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
            h, mi = _clock(t1, _ap(t2) if t2 and not _ap(t1) else "")
            a = base.replace(hour=h, minute=mi, tzinfo=tz1)
            b = None
            if t2:
                h, mi = _clock(t2)
                b = (_date(d2, now.astimezone(tz2)) or base).replace(hour=h, minute=mi, tzinfo=tz2)
                if b <= a and not d2:
                    b += timedelta(days=1)
        except (ValueError, KeyError):
            continue
        if known:
            ko = kst_range(a, b) if b else kst_text(a)
        else:
            def bare(d):
                return kst_text(d, False) + (" (한국은 다음날)" if d.astimezone(KST).date() > d.date() else "")
            ko = f"{bare(a)} ~ {bare(b)}" if b else bare(a)
        out.append((begin, m.end(), ko))
    return out


_TS = r"<t:(\d+)(?::[a-zA-Z])?>"
_TS_RANGE = re.compile(rf"(?:\bfrom\s+)?{_TS}\s*(?:-|–|—|~|to|until|through)\s*{_TS}", re.I)
_TS_ONE = re.compile(_TS)


def _from_ts(sec):
    return datetime.fromtimestamp(int(sec), tz=timezone.utc)


# ---------------------------------------------------------------- 번역 (무료)
# 공식 서버의 역할 태그: '@News' '@ClassicWorld News' '@CS Updates' (우리 서버에선 의미 없음)
_ROLE_TAG = re.compile(
    r"[ \t]*(?:<@&\d+>|(?<![\w/.])@(?!everyone\b|here\b)[A-Z]\w*(?:[ \t]+(?:World|CS|News|Updates?|Events?"
    r"|Sales?|Maintenance|Announcements?)\b)*)")
_URL = re.compile(r"<?https?://[^\s)>\]]+>?")
_TOKEN = re.compile(r"\[\s?\[\s?(\d+)\s?\]\s?\]")

# 번역 전에 뜻이 분명한 영어로 바꿔 둠
_BEFORE = [
    (re.compile(r"\bwe are (?:now )?live\b", re.I), "The servers are now open"),
    (re.compile(r"\bgame is (?:back )?up,? (?:ya['’]?ll|y['’]all)", re.I), "The game servers are now open, everyone"),
    (re.compile(r"\*\*(not|will not|all|no)\*\*", re.I), r"\1"),
    (re.compile(r"\bLith Harbou?r\b", re.I), "Lith Harbor"),
]
def _term_re(words, flags=0):
    return re.compile(r"(?<![\w가-힣])(?:" + "|".join(re.escape(w).replace(r"\ ", r"\s+")
                      for w in sorted(words, key=len, reverse=True)) + r")(?![A-Za-z0-9_])", flags)


_TERMS = {k.lower(): v for k, v in TERMS.items()}
_TERMS_RE, _NAMES_RE = _term_re(_TERMS, re.I), _term_re(NAMES)


def _maple_terms(text):
    """영어 원문 속 메이플 용어를 미리 한국 메이플 용어로 바꿔 둠 (번역기가 직역하지 못하게)."""
    text = re.sub(r"\bunscheduled (.{1,30}?) maintenance\b", r"\1 긴급 점검", text, flags=re.I)
    text = re.sub(r"\bscheduled (.{1,30}?) maintenance\b", r"\1 정기 점검", text, flags=re.I)
    text = re.sub(r"\bClassicWorld\b", "Classic World", text)
    text = _NAMES_RE.sub(lambda m: NAMES[re.sub(r"\s+", " ", m.group(0))], text)
    return _TERMS_RE.sub(lambda m: _TERMS[re.sub(r"\s+", " ", m.group(0)).lower()], text)


def _term_hits(text):
    """이 글에 나온 용어만 {영어: 한국어}"""
    one = lambda m: re.sub(r"\s+", " ", m.group(0))
    hits = {one(m): NAMES[one(m)] for m in _NAMES_RE.finditer(text)}
    hits.update({one(m): _TERMS[one(m).lower()] for m in _TERMS_RE.finditer(text)})
    return hits


def _translate_llm(chunk):
    """오픈소스 모델 번역. 시간·링크 자리나 숫자가 하나라도 빠지면 버림."""
    ko = llm.translate(chunk, _term_hits(chunk))
    if sorted(_TOKEN.findall(ko)) != sorted(_TOKEN.findall(chunk)):
        raise TranslateError("모델: 시간·링크 자리가 깨짐")
    nums = lambda t: set(re.findall(r"\d+", _TOKEN.sub("", t).replace(",", "")))
    if nums(chunk) - nums(ko):
        raise TranslateError(f"모델: 숫자 빠짐 {nums(chunk) - nums(ko)}")
    if not re.search(r"[가-힣]", ko) or len(ko) > 3 * len(chunk) + 200:
        raise TranslateError("모델: 이상한 결과")
    return ko


# 번역 후 메이플에서 쓰는 말로 바꿈: (번역기가 쓰는 말, 바꿀 말, 원문에 있어야 하는 영어)
_AFTER = [
    (r"유지\s?보수|유지\s?관리|정비", "점검", r"maintenance"),
    (r"애완동물|반려동물", "펫", r"\bpets?\b"),
    (r"왕실 스타일", "로얄 스타일", r"royal styles?"),
    (r"칠면조|터키", "칠면조", r"\bturkey\b"),
    (r"신체 건강|체력 단련|체력|피지컬 피트니스", "피지컬 피트니스", r"physical fitness"),
    (r"Lith Harbou?r|리스 ?하버|리스 ?항구|리스 ?항", "리스항구", r"lith harbor"),
    (r"캐시 ?샵|현금 ?상점|캐쉬 ?샵|캐시 ?상점", "캐시샵", r"cash shop"),
    (r"클래식 ?월드", "클래식 월드", r"classic ?world"),
    (r"Henesys|헤네시스", "헤네시스", r"henesys"),
    (r"예기치 않은|예상치 못한|예정되지 않은|예정에 없던|비정기적인", "긴급", r"\bunscheduled\b"),
    (r"예정된(?= .{0,12}(?:점검|패치))", "정기", r"\bscheduled\b"),
    (r"인내심을 (?:가져|가지고 기다려) ?주셔서|인내해 ?주셔서", "기다려 주셔서", r"patience"),
    (r"금지된 계정", "정지된 계정", r"banned"),
    (r"금지된 수", "정지된 수", r"banned"),
    (r"총 금지 수", "총 정지 수", r"banned"),
    (r"즐거운 휴일(?: 보내세요)?", "즐거운 연말 보내세요,", r"happy holidays"),
    (r"인내심에", "기다려 주신 점", r"patience"),
    (r"거기서 (?:만나요|뵙겠습니다|봐요)", "이벤트에서 만나요", r"see you there"),
]
_PARTICLE = {"를": "을", "는": "은", "가": "이", "와": "과", "로": "으로"}


def _has_final(word):
    code = ord(word[-1]) - 0xAC00
    return 0 <= code < 11172 and code % 28 != 0


def _polish(ko, en):
    for pat, new, need in _AFTER:
        if not re.search(need, en, re.I):
            continue

        def fix(m, new=new):
            mark, josa = m.group(1) or "", m.group(2) or ""
            if _has_final(new):
                josa = _PARTICLE.get(josa, josa)
            else:
                josa = {v: k for k, v in _PARTICLE.items()}.get(josa, josa)
            return new + mark + josa
        ko = re.sub(rf"(?:{pat})(\*\*)?(으로|를|을|는|은|가|이|와|과|로)?(?=[^가-힣]|$)", fix, ko)
        ko = re.sub(pat, new, ko)
    return ko


def _tidy_bold(line):
    """번역기가 망가뜨린 굵은 글씨(**) 정리."""
    parts = line.split("**")
    if len(parts) % 2 == 0:  # 짝이 안 맞으면 별표만 뺌
        return "".join(parts)
    out = parts[0]
    for i in range(1, len(parts)):
        seg = parts[i]
        if i % 2:
            core = seg.strip()
            if core:
                lead, tail = seg[:len(seg) - len(seg.lstrip())], seg[len(seg.rstrip()):]
                out += f"{lead}**{core}**{tail}"
            else:
                out += seg
        else:
            out += seg
    return out


def _chunks(text, size):
    out, buf = [], ""
    for line in text.split("\n"):
        while len(line) > size:
            if buf:
                out.append(buf)
                buf = ""
            cut = line.rfind(" ", size // 2, size) + 1 or size  # 단어 중간에서 안 자름
            out.append(line[:cut])
            line = line[cut:]
        if buf and len(buf) + len(line) + 1 > size:
            out.append(buf)
            buf = line
        else:
            buf = f"{buf}\n{line}" if buf else line
    if buf:
        out.append(buf)
    return out


def _google(text):
    r = requests.get(
        "https://translate.googleapis.com/translate_a/single",
        params={"client": "gtx", "sl": "en", "tl": "ko", "dt": "t", "q": text}, timeout=20)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    return "".join(seg[0] for seg in r.json()[0] if seg and seg[0])


def _mymemory(text):
    out = []
    for line in text.split("\n"):  # 한 번에 500바이트까지라 문장 단위로 나눔
        if not re.search(r"[A-Za-z]", _TOKEN.sub("", line)):
            out.append(line)
            continue
        pieces, buf = [], ""
        for sent in re.split(r"(?<=[.!?])\s+", line):
            for part in _chunks(sent, 400):
                if buf and len((buf + " " + part).encode()) > 450:
                    pieces.append(buf)
                    buf = part
                else:
                    buf = f"{buf} {part}".strip()
        pieces.append(buf)
        done = []
        for piece in pieces:
            r = requests.get("https://api.mymemory.translated.net/get",
                             params={"q": piece, "langpair": "en|ko"}, timeout=20)
            data = r.json() if r.status_code == 200 else {}
            ko = (data.get("responseData") or {}).get("translatedText") or ""
            if str(data.get("responseStatus")) != "200" or data.get("quotaFinished") or not ko:
                raise RuntimeError(f"HTTP {r.status_code}/{data.get('responseStatus')}")
            done.append(html.unescape(ko))
            time.sleep(0.3)
        out.append(" ".join(done))
    return "\n".join(out)


class TranslateError(Exception):
    pass


_google_rest = {"until": 0.0}


def _translate_chunk(chunk):
    """구글 → 막히면 예비 번역. 자리표시([[0]])가 빠지거나 겹친 결과는 버림."""
    want = sorted(_TOKEN.findall(chunk))
    why = []
    for name, fn, tries in (("예비", lambda t: _mymemory(_maple_terms(t)), 2), ("구글", _google, 2)):
        if name == "구글" and time.time() < _google_rest["until"]:
            continue
        for i in range(tries):
            try:
                ko = fn(chunk)
                if sorted(_TOKEN.findall(ko)) == want and re.search(r"[가-힣]", ko):
                    return ko
                if name == "구글" and "\n" in chunk:  # 줄 단위로 다시
                    ko = "\n".join(fn(ln) if re.search(r"[A-Za-z]{2}", _TOKEN.sub("", ln)) else ln
                                   for ln in chunk.split("\n"))
                    if sorted(_TOKEN.findall(ko)) == want:
                        return ko
                why.append(f"{name}: 시간·링크 자리가 깨짐")
                break
            except Exception as e:
                why.append(f"{name}: {e if isinstance(e, RuntimeError) else type(e).__name__}")
                if name == "구글" and "429" in str(e):
                    _google_rest["until"] = time.time() + 600  # 차단되면 10분 쉼
                    break
                if i + 1 < tries:
                    time.sleep(2)
    raise TranslateError(" / ".join(why) or "번역 서비스 쉬는 중")


def _prepare(text, now=None):
    """번역기에 보낼 글과, 번역 후 되돌릴 조각·한국시간 목록을 만듦."""
    text = re.sub(r"<a?:\w+:\d+>[ \t]*", "", text)  # 공식 서버 전용 이모지
    text = re.sub(r"<#\d+>", "공식 디스코드 채널", text)
    text = _ROLE_TAG.sub("", text)
    for pat, new in _BEFORE:
        text = pat.sub(new, text)
    saved, times = [], []

    def keep(value):
        saved.append(value)
        return f"[[{len(saved) - 1}]]"

    def keep_time(ko):
        times.append(ko)
        return keep(f"**{ko} (한국시간)**")

    # '[HERE](주소)' 는 통째로 보호 → 번역기가 링크를 풀어 버리지 못함
    text = re.sub(r"(?:\*\*)?\[\s*(?:\*\*)?here!?(?:\*\*)?\s*\]\((<?https?://[^\s)]+)\)(?:\*\*)?",
                  lambda m: keep(f"**[여기]({m.group(1)})**"), text, flags=re.I)
    text = _URL.sub(lambda m: keep(m.group(0)), text)
    text = _TS_RANGE.sub(lambda m: "at " + keep_time(kst_range(_from_ts(m.group(1)), _from_ts(m.group(2)))), text)
    text = _TS_ONE.sub(lambda m: keep_time(kst_text(_from_ts(m.group(1)))), text)
    for start, end, ko in reversed(plain_time_notes(text, now)):
        lead = text[:start]
        tail = text[end:]
        if lead.endswith("**") and tail.startswith("**"):
            lead, tail = lead[:-2], tail[2:]
        text = lead + keep_time(ko) + tail
    # 위에서 뒤에서부터 넣었으니 본문에 나온 순서로 정리
    order = [int(i) for i in _TOKEN.findall(text)]
    marks = [saved[i] for i in order if saved[i].endswith("(한국시간)**")]
    times = [t[2:].rsplit(" (한국시간)", 1)[0] for t in marks]
    return re.sub(r"\n{3,}", "\n\n", text).strip(), saved, list(dict.fromkeys(times))


def time_header(times):
    return f"🕐 **한국시간 기준: {' / '.join(times)}**\n\n" if times else ""


def translate_ko(text, now=None, engine=None):
    """번역문 + 한국시간 요약 줄. 시간 표기는 모두 한국시간으로 바꿔서 넣음."""
    source, saved, times = _prepare(text, now)
    if re.search(r"[A-Za-z]{2}", _TOKEN.sub("", source)):
        body = []
        for chunk in _chunks(source, 1500):
            body.append(_polish((engine or _translate_chunk)(chunk), chunk))
            time.sleep(0.3)
        body = "\n".join(body)
    else:
        body = source
    for i, value in enumerate(saved):  # '(한국시간) 에서' → '(한국시간)에'
        if value.endswith("(한국시간)**"):
            body = re.sub(rf"(\[\s?\[\s?{i}\s?\]\s?\]) ?(\*\*)? ?(?:에서|에)(?=[^가-힣]|$)",
                          lambda m: m.group(1) + (m.group(2) or "") + "에", body)
    lines = []
    for line in body.split("\n"):
        line = _tidy_bold(line)

        def restore(m, line=line):
            value = saved[int(m.group(1))]
            if value.startswith("**"):
                if line[:m.start()].count("**") % 2:  # 이미 굵은 글씨 안이면 별표 중복 안 함
                    value = value[2:-2]
                before = line[m.start() - 1:m.start()]
                if before and (before.isalnum() or before in ",.!?)"):
                    value = " " + value
            return value
        lines.append(_TOKEN.sub(restore, line))
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return time_header(times) + body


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
def send_embeds(channel_id, title, text, color, ping=None, images=None, url=None, on_first=None):
    chunks = _chunks(text, EMBED_TEXT_LIMIT) or [" "]
    images = images or []
    first = None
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
        sent = api("POST", f"/channels/{channel_id}/messages", json=payload)
        first = first or sent
        if i == 0 and on_first:
            on_first()
    for extra in images[1:4]:
        api("POST", f"/channels/{channel_id}/messages",
            json={"content": extra, "allowed_mentions": {"parse": []}})
    return first


def ping_for(feed, ids):
    if feed["ping"] == "everyone":
        return ("@everyone", {"parse": ["everyone"]})
    if feed["ping"] == "role" and ids.get("role"):
        return (f"<@&{ids['role']}>", {"parse": [], "roles": [ids["role"]]})
    return None


PENDING_MARK = "⏳ 번역 중이에요"
OLD_ERROR_MARK = "(번역 서비스 오류로"
IMAGE_ONLY = "🖼️ 공지 이미지"


def _sent_at(message_id):
    return datetime.fromtimestamp(((int(message_id) >> 22) + 1420070400000) / 1000, tz=timezone.utc)


def pending_text(original, now=None):
    """번역이 막혔을 때: 한국시간은 바로 알려 주고, 번역은 되는 대로 이 글을 고쳐서 채움."""
    try:
        header = time_header(_prepare(original, now)[2])
    except Exception:
        header = ""
    return header + PENDING_MARK + ". 끝나면 이 글이 자동으로 번역본으로 바뀌어요. (원문은 바로 아래)"


def relay(msg, feed, ids, on_first=None, prev_id=None):
    original = message_text(msg)
    images = message_images(msg)
    if not original and not images:
        return
    jump = f"https://discord.com/channels/{ids['guild']}/{ids['src']}/{msg['id']}"
    now = _sent_at(msg["id"])

    if not original:  # 이미지만 있는 글: 바로 앞 공지에 딸린 그림이면 알림을 또 보내지 않음
        follow = bool(prev_id) and now - _sent_at(prev_id) < timedelta(minutes=10)
        send_embeds(ids["dst"], feed["title"], IMAGE_ONLY, TRANSLATED_COLOR,
                    ping=None if follow else ping_for(feed, ids), images=images, url=jump, on_first=on_first)
        return

    # 알림부터 바로 울리고(한국시간 포함), 번역은 몇 초 뒤 같은 글에 채움
    posted = send_embeds(ids["dst"], feed["title"], pending_text(original, now), TRANSLATED_COLOR,
                         ping=ping_for(feed, ids), images=images, url=jump, on_first=on_first)
    try:
        send_embeds(ids["dst"], "📄 원본 (공식 디스코드 그대로)", original, ORIGINAL_COLOR, url=jump)
    except Exception as e:  # 번역본은 이미 올라갔으니 다시 알림 보내지 않음
        print(f"[{feed['key']}] 원본 붙이기 실패: {e}")
    if llm.MODEL and len(original) < 3000:  # 1분쯤 뒤 더 자연스러운 번역으로 교체 (알림 없음)
        _refine.put((posted, msg["id"], feed, ids, msg))
        _start_refiner()
    try:
        rewrite(posted, msg["id"], feed, ids, src=msg)
    except Exception as e:
        print(f"[{feed['key']}] 번역 실패, 나중에 다시 시도: {e}")
        _pending[feed["key"]] = True


# 번역을 못 채운 글이 있는지 (켜질 때는 한 번 확인)
_pending, _pending_next, _pending_fails = {}, {}, {}


def retry_pending(feed, ids):
    """번역에 실패했던 글을 찾아서, 새 알림 없이 그 글을 번역본으로 고침."""
    key = feed["key"]
    if not _pending.get(key, True) or time.time() < _pending_next.get(key, 0):
        return
    pat = re.compile(rf"/channels/{ids['guild']}/{ids['src']}/(\d+)")
    recent = api("GET", f"/channels/{ids['dst']}/messages", params={"limit": 100}) or []
    recent.sort(key=lambda m: int(m["id"]))
    left = 0
    for i, m in enumerate(recent):
        embed = (m.get("embeds") or [{}])[0]
        text = embed.get("description") or ""
        if embed.get("title") != feed["title"] or not (PENDING_MARK in text or text.startswith(OLD_ERROR_MARK)):
            continue
        hit = pat.search(embed.get("url") or "")
        if not hit and i + 1 < len(recent):  # 예전 글은 바로 다음 「원본」 글에 링크가 있음
            hit = pat.search(((recent[i + 1].get("embeds") or [{}])[0]).get("url") or "")
        if not hit:
            continue
        try:
            rewrite(m, hit.group(1), feed, ids)
            print(f"[{key}] 밀렸던 번역 채움: {hit.group(1)}")
        except ApiError as e:
            if e.status not in (403, 404):  # 원본이 지워졌거나 내 글이 아니면 그만둠
                left += 1
            print(f"[{key}] 밀린 번역 처리 실패: {e}")
        except Exception as e:
            left += 1
            print(f"[{key}] 밀린 번역 다시 실패: {e}")
        time.sleep(1)
    _pending[key] = left > 0
    _pending_fails[key] = _pending_fails.get(key, 0) + 1 if left else 0
    _pending_next[key] = time.time() + min(900, 60 * 2 ** (_pending_fails[key] - 1)) if left else 0


def rewrite(posted, source_id, feed, ids, src=None, engine=None):
    """이미 올린 번역 글(posted)을 다시 번역해서 수정."""
    src = src or api("GET", f"/channels/{ids['src']}/messages/{source_id}")
    body = _chunks(translate_ko(message_text(src), _sent_at(source_id), engine), EMBED_TEXT_LIMIT)
    embed = {"title": feed["title"], "description": body[0], "color": TRANSLATED_COLOR,
             "url": f"https://discord.com/channels/{ids['guild']}/{ids['src']}/{source_id}"}
    images = message_images(src)
    if images:
        embed["image"] = {"url": images[0]}
    api("PATCH", f"/channels/{ids['dst']}/messages/{posted['id']}",
        json={"embeds": [embed], "allowed_mentions": {"parse": []}})
    for more in body[1:] if engine is None else []:  # 아주 긴 공지는 이어서 올림
        send_embeds(ids["dst"], "🍁 (이어서)", more, TRANSLATED_COLOR)


_refine, _refiner = queue.Queue(), {"on": False}


def _start_refiner():
    if not _refiner["on"]:
        _refiner["on"] = True
        threading.Thread(target=_refine_loop, daemon=True).start()


def _refine_loop():
    """느린 모델 번역은 따로 돌려서 새 공지 확인이 멈추지 않게 함."""
    while True:
        posted, source_id, feed, ids, src = _refine.get()
        for _ in range(120):  # 모델 준비를 최대 20분 기다림
            if llm.ready():
                break
            time.sleep(10)
        for attempt in range(2):
            try:
                rewrite(posted, source_id, feed, ids, src=src, engine=_translate_llm)
                print(f"[{feed['key']}] 모델 번역으로 교체: {source_id}")
                break
            except Exception as e:  # 실패하면 먼저 올린 번역을 그대로 둠
                print(f"[{feed['key']}] 모델 번역 실패: {e}")


_CHECKED_DST = set()
_bad = {}


def last_posted_source_id(ids):
    """번역 채널 최근 글의 원본 링크에서 마지막으로 처리한 원본 글 번호를 찾음."""
    pat = re.compile(rf"/channels/{ids['guild']}/{ids['src']}/(\d+)")
    best = None
    for m in api("GET", f"/channels/{ids['dst']}/messages", params={"limit": 100}) or []:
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
        posted = last_posted_source_id(ids)
        _CHECKED_DST.add(feed["key"])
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
        done = lambda mid=msg["id"]: save_state(state, mid)  # 알림이 나간 순간 저장 → 같은 알림 반복 방지
        try:
            relay(msg, feed, ids, on_first=done, prev_id=last_id)
        except ApiError as e:
            if load_state(state) != msg["id"]:  # 아직 하나도 못 올림
                _bad[msg["id"]] = _bad.get(msg["id"], 0) + 1
                if e.status != 400 or _bad[msg["id"]] < 5:
                    raise
            print(f"[{feed['key']}] {msg['id']} 일부를 못 올림: {e}")
        save_state(state, msg["id"])
        last_id = msg["id"]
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
        except ApiError as e:
            if e.status != 404:  # 잠깐 오류일 땐 새로 올리지 않음 (신청자 역할이 날아가는 것 방지)
                raise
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
    if wanted != have:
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
    "3️⃣ 지금 노래 끄고 다음 곡 바로: `!!fi`"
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
    if msgs and mine and msgs[0]["id"] == mine[0]["id"] and len(mine) == 1 \
            and mine[0]["content"].strip() == STICKY_TEXT.strip():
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
            if not test_mode:
                retry_pending(feed, ids)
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
                sticky_fails, sticky_next = 0, time.time() + 15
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
    poll = int(os.environ.get("POLL_SECONDS", "3") or 3)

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
