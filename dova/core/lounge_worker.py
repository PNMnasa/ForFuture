"""Luồng chạy nền 24/7 cho kênh #lounge (@PM & @Intern)."""

import logging
import random
import time
from typing import Protocol, TypedDict
lazy import threading

from dova.environment.fake_env import LOUNGE_BANTER_POOL, VirtualWeather
lazy from dova.client.ui.studio_ui import AICodingASMRStudio
lazy from dova.context import WorkerContext
lazy from dova.integrations.stream_chat import ChatMessage
lazy from dova.integrations.vtuber_bridge import VTubeStudioBridge
lazy from dova.shared.virtual_clock import VirtualClock

from . import llm_engine
from .llm_engine import extract_json_safe


class _ChatCompletionResponseMessage(TypedDict):
    content: str | None
    role: str
    tool_calls: object | None
    function_call: object | None


class _ChatCompletionResponseChoice(TypedDict):
    index: int
    message: _ChatCompletionResponseMessage
    logprobs: object | None
    finish_reason: str | None


class _CreateChatCompletionResponse(TypedDict):
    id: str
    object: str
    created: int
    model: str
    choices: list[_ChatCompletionResponseChoice]
    usage: object


class _MessageSource(Protocol):
    def poll_messages(self, max_items: int = 5) -> list[ChatMessage]: ...


logger = logging.getLogger(__name__)

LOUNGE_TOPICS = [
    "late-night coding fuel (coffee, matcha, snacks)",
    "funny git mistakes or accidentally pushing debug prints",
    "mechanical keyboard switches and typing ASMR sounds",
    "upcoming product demo and keeping scope simple",
    "classic Python bugs like mutable default arguments or regex",
    "weekend plans after finishing this sprint",
]

IDLE_ACTIONS = [
    "@Intern is refilling iced coffee...",
    "@PM is updating sprint notes...",
    "@Intern is stretching shoulders...",
    "@PM is checking the release checklist...",
    "@Intern is reacting with 👍 in #lounge...",
]


def generate_lounge_banter_05b() -> list[tuple[str, str, str]]:
    """Gọi thẳng chat_llm để sinh 2 câu thoại ngắn cho @PM và @Intern."""
    if llm_engine.chat_llm is None:
        return random.choice(LOUNGE_BANTER_POOL)  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather

    topic = random.choice(LOUNGE_TOPICS)  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
    prompt = (
        f"Topic: {topic}. "
        f"Write a 2-line casual Slack banter between @PM and @Intern. "
        f"Each message MUST be under 12 words. No code blocks. "
        f'Return JSON: {{"pm": "...", "intern": "..."}}'
    )

    try:
        with llm_engine.get_chat_lock():
            res = llm_engine.chat_llm.create_chat_completion(
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You generate ultra-short, witty dev team chat messages. "
                            "Valid JSON only."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                max_tokens=85,
                temperature=0.85,
                repeat_penalty=1.2,
            )
        raw_res: _CreateChatCompletionResponse = res  # type: ignore[assignment]  # non-streaming path; union narrowed at runtime
        raw_content = str(raw_res["choices"][0]["message"]["content"])
        data = extract_json_safe(raw_content)

        pm_msg = str(data.get("pm", "")).strip()[:95]
        intern_msg = str(data.get("intern", "")).strip()[:95]

        if pm_msg and intern_msg:
            if random.random() < PM_FIRST_CHANCE:  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
                return [("pm", "@PM", pm_msg), ("intern", "@Intern", intern_msg)]
            return [("intern", "@Intern", intern_msg), ("pm", "@PM", pm_msg)]
    except Exception as e:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
        logger.debug("lounge banter generation failed, using fallback pool: %s", e)

    return random.choice(LOUNGE_BANTER_POOL)  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather


def _generate_viewer_reply(author: str, text: str) -> tuple[str, str, str]:
    """Generate a short friendly reply to a livestream viewer message."""
    role_key, sender_name = random.choice([("pm", "@PM"), ("intern", "@Intern")])  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
    fallbacks = [
        f"Thanks for hanging out, {author}!",
        f"Appreciate the message, {author}! Enjoy the rain & coding vibes.",
        f"Good eye, {author}! @Coder is deep in flow right now.",
    ]
    if llm_engine.chat_llm is None:
        return role_key, sender_name, random.choice(fallbacks)  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather

    try:
        with llm_engine.get_chat_lock():
            res = llm_engine.chat_llm.create_chat_completion(
                messages=[
                    {
                        "role": "system",
                        "content": (
                            f"You are {sender_name} hanging out in a chill late-night "
                            "coding livestream chat. "
                            "Reply to the viewer warmly in ONE short sentence (under 14 words). "
                            "No quotes."
                        ),
                    },
                    {"role": "user", "content": f"{author}: {text}"},
                ],
                max_tokens=45,
                temperature=0.8,
                repeat_penalty=1.15,
            )
        raw_reply_res: _CreateChatCompletionResponse = res  # type: ignore[assignment]  # non-streaming path; union narrowed at runtime
        reply = llm_engine.strip_think_tags(
            str(raw_reply_res["choices"][0]["message"]["content"]),
        ).strip()[:110]
        if reply:
            return role_key, sender_name, reply
    except Exception as e:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
        logger.debug("viewer reply generation failed: %s", e)

    return role_key, sender_name, random.choice(fallbacks)  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather


COMMAND_COOLDOWN_SEC = 10.0
# Tuned simulation thresholds for spontaneous viewer replies (not magic constants).
VIEWER_REPLY_MIN_GAP_SEC = 12.0  # minimum seconds between spontaneous replies
VIEWER_REPLY_CHANCE = 0.45  # probability a reply fires once the gap has elapsed
PM_FIRST_CHANCE = 0.5  # probability the PM speaks before the Intern in banter
IDLE_ACTION_CHANCE = 0.45  # probability an idle typing action plays per cycle
COMMANDS_HELP = "Commands: !help · !status · !weather · !rain on|off|0-100 · !coffee · !stretch"


def _handle_chat_command(  # noqa: C901, PLR0912, PLR0913, PLR0917, PLR0911 - complexity kept to avoid a risky refactor of streaming logic; branch structure kept to avoid a risky refactor; parameter list kept to avoid a risky refactor; positional parameter list kept to avoid a risky refactor; branch structure kept to avoid a risky refactor
    msg: ChatMessage,
    studio: AICodingASMRStudio,
    weather: VirtualWeather | None,
    vtuber: VTubeStudioBridge | None,
    fake_clock: VirtualClock | None,
    cooldowns: dict[str, float],
) -> bool:
    """Handle interactive livestream viewer commands (!rain, !weather, !coffee, etc.)."""
    raw = msg.text.strip()
    if not raw.startswith("!"):
        return False

    parts = raw.split()
    cmd = parts[0].lower()
    arg = parts[1].lower() if len(parts) > 1 else ""
    now = time.monotonic()

    if cmd not in ("!help", "!status", "!weather", "!rain", "!coffee", "!stretch"):
        return False

    if now - cooldowns.get(cmd, 0.0) < COMMAND_COOLDOWN_SEC:
        return True

    if cmd == "!help":
        cooldowns[cmd] = now
        studio.push_chat_msg("lounge", "pm", "@PM", COMMANDS_HELP, auto_focus=False)
        return True

    if cmd == "!status":
        cooldowns[cmd] = now
        clock_text = fake_clock.now_hhmm() if fake_clock is not None else "--:--"
        weather_text = weather.badge_text() if weather is not None else "Unknown"
        studio.push_chat_msg(
            "lounge",
            "pm",
            "@PM",
            f"Studio {clock_text} · {weather_text} · Keep coding!",
            auto_focus=False,
        )
        return True

    if cmd == "!weather" and weather is not None:
        cooldowns[cmd] = now
        state = weather.cycle_weather()
        studio.push_chat_msg(
            "lounge",
            "pm",
            "@PM",
            f"{msg.author} switched weather → {state['icon']} {state['name']} ({state['temp']})",
            auto_focus=False,
        )
        return True

    if cmd == "!rain" and weather is not None:
        if arg == "on":
            weather.set_rain_enabled(enabled=True)
            reply = f"{msg.author} turned ambient rain ON 🌧️"
        elif arg == "off":
            weather.set_rain_enabled(enabled=False)
            reply = f"{msg.author} paused ambient rain 🔇"
        elif arg.isdigit():
            applied = weather.set_rain_volume(int(arg))
            reply = f"{msg.author} set rain volume to {applied}% 🌧️"
        else:
            return True
        cooldowns[cmd] = now
        studio.push_chat_msg("lounge", "pm", "@PM", reply, auto_focus=False)
        return True

    if cmd in ("!coffee", "!stretch") and vtuber is not None:
        cooldowns[cmd] = now
        if cmd == "!coffee":
            vtuber.trigger_state("COFFEE_BREAK")
            studio.push_chat_msg(
                "lounge",
                "coder",
                "@Coder",
                f"*sips coffee for {msg.author}* ☕",
                auto_focus=False,
            )
        else:
            vtuber.trigger_state("STRETCH")
            studio.push_chat_msg(
                "lounge",
                "coder",
                "@Coder",
                f"*takes a quick stretch - thanks {msg.author}!*",
                auto_focus=False,
            )
        return True

    return False


def _drain_stream_chat(  # noqa: PLR0913, PLR0917 - parameter list kept to avoid a risky refactor; positional parameter list kept to avoid a risky refactor
    studio: AICodingASMRStudio,
    stream_chat: _MessageSource | None,
    stop_event: threading.Event,
    last_reply_time: float,
    weather: VirtualWeather | None = None,
    vtuber: VTubeStudioBridge | None = None,
    fake_clock: VirtualClock | None = None,
    cooldowns: dict[str, float] | None = None,
) -> float:
    """Display queued viewer messages in #lounge, run commands, and occasionally reply."""
    if stream_chat is None:
        return last_reply_time

    if cooldowns is None:
        cooldowns = {}

    messages = stream_chat.poll_messages(max_items=5)
    for msg in messages:
        if stop_event.is_set():
            return last_reply_time
        sender = f"[{msg.platform.upper()}] {msg.author}"
        studio.push_chat_msg("lounge", msg.platform, sender, msg.text, auto_focus=False)

        if _handle_chat_command(msg, studio, weather, vtuber, fake_clock, cooldowns):
            continue

        now = time.monotonic()
        if (
            now - last_reply_time >= VIEWER_REPLY_MIN_GAP_SEC
            and random.random() < VIEWER_REPLY_CHANCE  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
        ):
            last_reply_time = now
            role_key, replier, reply = _generate_viewer_reply(msg.author, msg.text)
            studio.push_chat_typing(f"{replier} is replying to {msg.author}...")
            if stop_event.wait(0.9):
                return last_reply_time
            studio.push_chat_msg("lounge", role_key, replier, reply, auto_focus=False)
            studio.push_chat_typing("All caught up")
    return last_reply_time


def independent_lounge_chatter(ctx: WorkerContext) -> None:  # noqa: C901, PLR0912, PLR0915 - complexity kept to avoid a risky refactor of streaming logic; branch structure kept to avoid a risky refactor; statement count kept to avoid a risky refactor
    """Luồng #lounge chạy độc lập 24/7, kèm đọc chat & lệnh tương tác livestream."""
    studio = ctx.studio
    stop_event = ctx.stop_event
    fake_clock = ctx.fake_clock
    weather = ctx.services.weather
    vtuber = ctx.services.vtuber
    memory = ctx.services.memory
    stream_chat = ctx.bridges.stream_chat
    x_bridge = ctx.bridges.x_bridge
    github_bridge = ctx.bridges.github_bridge
    discord_bridge = ctx.bridges.discord_bridge
    voice_bridge = ctx.bridges.voice_bridge
    vision_bridge = ctx.bridges.vision_bridge
    studio.push_chat_msg(
        "lounge",
        "pm",
        "@PM",
        "Night crew assembled! Drop blockers here, otherwise happy coding 🙌",
    )
    studio.push_chat_msg(
        "lounge",
        "intern",
        "@Intern",
        "Coffee ready, watching @Coder & @Reviewer pair up!",
    )

    connected: list[str] = []
    if stream_chat is not None:
        connected.extend(p.title() for p in stream_chat.active_platforms())
    if x_bridge is not None and x_bridge.can_read:
        connected.append("X")
    if github_bridge is not None and github_bridge.can_read:
        connected.append("GitHub")
    if discord_bridge is not None and discord_bridge.can_read:
        connected.append("Discord")
    if voice_bridge is not None and voice_bridge.can_listen:
        connected.append("Voice STT")
    if vision_bridge is not None and vision_bridge.is_active:
        connected.append("Vision")
    if connected:
        joined = ", ".join(connected)
        studio.push_chat_msg(
            "lounge",
            "pm",
            "@PM",
            f"Live chat connected: {joined} 📡 · Type !help for commands",
            auto_focus=False,
        )

    last_reply_time = 0.0
    cooldowns: dict[str, float] = {}
    next_banter_at = time.monotonic() + random.uniform(10.0, 16.0)  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather

    def drain_all() -> float:
        nonlocal last_reply_time
        for source in (
            stream_chat,
            x_bridge,
            github_bridge,
            discord_bridge,
            voice_bridge,
            vision_bridge,
        ):
            last_reply_time = _drain_stream_chat(
                studio,
                source,
                stop_event,
                last_reply_time,
                weather,
                vtuber,
                fake_clock,
                cooldowns,
            )
        return last_reply_time

    while not stop_event.is_set():
        drain_all()
        if stop_event.is_set():
            return

        if time.monotonic() < next_banter_at:
            if stop_event.wait(1.0):
                return
            continue

        convo = generate_lounge_banter_05b()
        for role_key, sender_name, msg in convo:
            if stop_event.is_set():
                return
            studio.push_chat_typing(f"{sender_name} is typing in #lounge...")
            if stop_event.wait(1.0):
                return
            studio.push_chat_msg("lounge", role_key, sender_name, msg, auto_focus=False)
            if memory is not None:
                memory.log_message("lounge", sender_name, msg)
            if voice_bridge is not None and voice_bridge.can_speak:
                voice_bridge.speak_async(msg)
            studio.push_chat_typing("All caught up")
            if stop_event.wait(1.8):
                return
            drain_all()

        if random.random() < IDLE_ACTION_CHANCE:  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
            studio.push_chat_typing(random.choice(IDLE_ACTIONS))  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
            if stop_event.wait(random.uniform(2.0, 3.5)):  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
                return
            studio.push_chat_typing("All caught up")

        next_banter_at = time.monotonic() + random.uniform(10.0, 16.0)  # noqa: S311 - non-crypto randomness is intentional for simulated jitter/weather
