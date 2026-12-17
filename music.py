"""
메이플 음악봇 (ALL 게임 정보 공유방)

하는 일
  · 「…음악듣기」 음성방에 24시간 들어가 있으면서 기본곡(엘리니아 1시간)을 반복 재생
  · 「…노래신청」 채팅방에 노래 제목(또는 유튜브 링크)만 치면 지금 곡을 끄고 바로 그 곡을 반복 재생
  · 「기본」 이라고 치면 다시 엘리니아로 돌아감
  · GitHub Actions에서 몇 시간씩 켜져 있고, 끝나면 다음 실행이 바로 이어받음

필요한 값
  DISCORD_TOKEN  (GitHub Secrets) 디스코드 봇 토큰 (번역봇과 같은 봇)
  RUN_MINUTES    이번 실행에서 켜져 있을 시간(분)
"""

import asyncio
import os
import re
import time

import discord
import yt_dlp

TOKEN = os.environ.get("DISCORD_TOKEN", "").strip()
RUN_MINUTES = float(os.environ.get("RUN_MINUTES", "340") or 340)
DEFAULT_QUERY = os.environ.get("DEFAULT_QUERY", "Maplestory One hour Ellinia Music")
DEFAULT_NAME = "엘리니아 (기본곡)"
VOICE_HINT = "음악듣기"
TEXT_HINT = "노래신청"
BITRATE = 96  # 서버 음성방 최대치와 맞춤
BACK_TO_DEFAULT = {"기본", "기본곡", "처음으로", "엘리니아로", "원래대로"}
FILLER = re.compile(r"\s*(좀\s*)?(틀어\s*줘|틀어\s*주세요|틀어줘요|틀어|재생\s*해?\s*줘?|신청(합니다|해요|이요)?|부탁(해요|합니다)?)[\s!~.?]*$")

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
client = discord.Client(intents=intents)

state = {
    "query": DEFAULT_QUERY,
    "label": DEFAULT_NAME,
    "by": None,          # 신청한 사람
    "gen": 0,            # 신청이 들어올 때마다 1씩 올라감
    "announced_gen": -1,
}
channels = {"voice": None, "text": None}
started_at = time.time()


# ---------------------------------------------------------------- 유튜브(실패하면 사운드클라우드) 검색
YDL_BASE = {
    "format": "bestaudio[acodec=opus]/bestaudio/best",
    "quiet": True,
    "no_warnings": True,
    "noplaylist": True,
    "skip_download": True,
}
CLIENT_TRIES = [
    {},
    {"extractor_args": {"youtube": {"player_client": ["tv", "web_safari"]}}},
    {"extractor_args": {"youtube": {"player_client": ["mweb", "ios"]}}},
]


def find_track(query):
    q = query.strip()
    if re.match(r"https?://", q):
        targets = [q]
    else:
        targets = [f"ytsearch1:{q}", f"scsearch1:{q}"]
    last_error = None
    for target in targets:
        tries = CLIENT_TRIES if target.startswith(("ytsearch", "http")) else [{}]
        for extra in tries:
            try:
                with yt_dlp.YoutubeDL({**YDL_BASE, **extra}) as ydl:
                    info = ydl.extract_info(target, download=False)
                if info and "entries" in info:
                    entries = [e for e in info["entries"] if e]
                    if not entries:
                        continue
                    info = entries[0]
                if not info or not info.get("url"):
                    continue
                print(f"[검색 성공] {target} → {info.get('title')} ({info.get('extractor_key')})", flush=True)
                return {
                    "title": info.get("title") or q,
                    "url": info["url"],
                    "page": info.get("webpage_url") or "",
                    "headers": info.get("http_headers") or {},
                    "source": info.get("extractor_key") or "",
                }
            except Exception as e:  # 다음 방법으로 재시도
                last_error = e
                print(f"[검색 실패] {target} {extra}: {str(e)[:200]}", flush=True)
    print(f"[검색 최종 실패] {q}: {last_error}", flush=True)
    return None


def make_source(track):
    headers = "".join(f"{k}: {v}\r\n" for k, v in track["headers"].items())
    before = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -nostdin"
    if headers:
        before += f' -headers "{headers}"'
    return discord.FFmpegOpusAudio(track["url"], bitrate=BITRATE, before_options=before, options="-vn")


# ---------------------------------------------------------------- 채널 찾기 / 연결
def find_channels():
    for guild in client.guilds:
        voice = next((c for c in guild.voice_channels if VOICE_HINT in c.name), None)
        text = next((c for c in guild.text_channels if TEXT_HINT in c.name), None)
        if voice and text:
            channels["voice"], channels["text"] = voice, text
            return True
    return False


async def ensure_connected():
    voice = channels["voice"]
    vc = voice.guild.voice_client
    if vc and vc.is_connected():
        if vc.channel.id != voice.id:
            await vc.move_to(voice)
        return vc
    if vc:
        try:
            await vc.disconnect(force=True)
        except Exception:
            pass
    vc = await voice.connect(timeout=30, reconnect=True, self_deaf=True)
    return vc


async def say(text):
    try:
        await channels["text"].send(text, allowed_mentions=discord.AllowedMentions(users=False))
    except Exception as e:
        print("[채팅 실패]", e, flush=True)


# ---------------------------------------------------------------- 재생 루프
async def player():
    fails = 0
    while True:
        try:
            vc = await ensure_connected()
        except Exception as e:
            print("[음성 연결 실패]", e, flush=True)
            await asyncio.sleep(10)
            continue

        gen, query = state["gen"], state["query"]
        track = await asyncio.to_thread(find_track, query)
        if gen != state["gen"]:
            continue  # 찾는 동안 새 신청이 들어옴
        if not track:
            fails += 1
            if query != DEFAULT_QUERY:
                await say(f"😢 「{state['label']}」 노래를 못 찾았어요. 제목을 조금 바꿔서 다시 써 주세요! (기본곡으로 돌아가요)")
                state.update(query=DEFAULT_QUERY, label=DEFAULT_NAME, by=None, gen=state["gen"] + 1)
            await asyncio.sleep(min(60, 5 * fails))
            continue
        fails = 0

        if state["announced_gen"] != gen and state["by"]:
            state["announced_gen"] = gen
            link = f" <{track['page']}>" if track["page"] else ""
            await say(f"🎵 지금 나오는 곡: **{track['title']}** (신청: {state['by']}){link}")
        state["announced_gen"] = gen

        done = asyncio.Event()

        def after(err, _done=done):
            if err:
                print("[재생 오류]", err, flush=True)
            client.loop.call_soon_threadsafe(_done.set)

        try:
            if vc.is_playing() or vc.is_paused():
                vc.stop()
            vc.play(make_source(track), after=after)
            print(f"[재생] {track['title']}", flush=True)
        except Exception as e:
            print("[재생 시작 실패]", e, flush=True)
            await asyncio.sleep(5)
            continue
        await done.wait()  # 곡이 끝나면(또는 신청으로 멈추면) 처음으로 → 같은 곡 반복 / 새 곡


@client.event
async def on_ready():
    print(f"로그인: {client.user}", flush=True)
    if not find_channels():
        print(f"'{VOICE_HINT}' 음성방 / '{TEXT_HINT}' 채팅방을 못 찾았어요", flush=True)
        await client.close()
        return
    if not getattr(client, "_player_started", False):
        client._player_started = True
        client.loop.create_task(player())
        client.loop.create_task(stopper())


@client.event
async def on_message(msg):
    if msg.author.bot or not channels["text"] or msg.channel.id != channels["text"].id:
        return
    text = msg.content.strip()
    if not text or text.startswith(("m!", "/", "!")):
        return
    text = FILLER.sub("", text).strip() or text
    if text in BACK_TO_DEFAULT:
        state.update(query=DEFAULT_QUERY, label=DEFAULT_NAME, by=msg.author.display_name, gen=state["gen"] + 1)
    else:
        state.update(query=text, label=text, by=msg.author.display_name, gen=state["gen"] + 1)
    try:
        await msg.add_reaction("🎵")
    except Exception:
        pass
    vc = msg.guild.voice_client
    if vc and (vc.is_playing() or vc.is_paused()):
        vc.stop()  # 지금 곡을 끄면 재생 루프가 새 곡을 찾아 틀어줌


async def stopper():
    """정해진 시간이 지나면 깔끔하게 나감 → 다음 실행이 이어받음."""
    await asyncio.sleep(max(60, RUN_MINUTES * 60))
    print("시간 종료: 다음 실행에 넘겨요", flush=True)
    for vc in client.voice_clients:
        try:
            await vc.disconnect(force=True)
        except Exception:
            pass
    await client.close()


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("DISCORD_TOKEN 이 비어 있어요")
    client.run(TOKEN, log_handler=None)
