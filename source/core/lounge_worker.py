"""Luồng chạy nền 24/7 cho kênh #lounge (@PM & @Intern)."""
from __future__ import annotations

import logging
import random
import threading
from typing import TYPE_CHECKING

from ..environment.fake_env import LOUNGE_BANTER_POOL
from . import llm_engine
from .llm_engine import extract_json_safe

if TYPE_CHECKING:
    from ..ui.studio_ui import AICodingASMRStudio

logger = logging.getLogger(__name__)

LOUNGE_TOPICS = [
    "late-night coding fuel (coffee, matcha, snacks)",
    "funny git mistakes or accidentally pushing debug prints",
    "mechanical keyboard switches and typing ASMR sounds",
    "upcoming product demo and keeping scope simple",
    "classic Python bugs like mutable default arguments or regex",
    "weekend plans after finishing this sprint",
]


def generate_lounge_banter_05b() -> list[tuple[str, str, str]]:
    """Gọi thẳng chat_llm để sinh 2 câu thoại ngắn cho @PM và @Intern."""
    if llm_engine.chat_llm is None:
        return random.choice(LOUNGE_BANTER_POOL)

    topic = random.choice(LOUNGE_TOPICS)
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
                    {"role": "system", "content": "You generate ultra-short, witty dev team chat messages. Valid JSON only."},
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                max_tokens=85,
                temperature=0.85,
                repeat_penalty=1.2,
            )
        raw_content = res["choices"][0]["message"]["content"]
        data = extract_json_safe(raw_content)

        pm_msg = str(data.get("pm", "")).strip()[:95]
        intern_msg = str(data.get("intern", "")).strip()[:95]

        if pm_msg and intern_msg:
            if random.random() < 0.5:
                return [("pm", "@PM", pm_msg), ("intern", "@Intern", intern_msg)]
            return [("intern", "@Intern", intern_msg), ("pm", "@PM", pm_msg)]
    except Exception as e:  # noqa: BLE001
        logger.debug("lounge banter generation failed, using fallback pool: %s", e)

    return random.choice(LOUNGE_BANTER_POOL)


def independent_lounge_chatter(studio: AICodingASMRStudio, stop_event: threading.Event) -> None:
    """Luồng #lounge chạy độc lập 24/7."""
    studio.push_chat_msg("lounge", "pm", "@PM", "Night crew assembled! Drop blockers here, otherwise happy coding 🙌")
    studio.push_chat_msg("lounge", "intern", "@Intern", "Coffee ready, watching @Coder & @Reviewer pair up!")

    while not stop_event.is_set():
        if stop_event.wait(random.uniform(10.0, 16.0)):
            return

        convo = generate_lounge_banter_05b()
        for role_key, sender_name, msg in convo:
            if stop_event.is_set():
                return
            studio.push_chat_typing(f"{sender_name} is typing in #lounge...")
            if stop_event.wait(1.0):
                return
            studio.push_chat_msg("lounge", role_key, sender_name, msg, auto_focus=False)
            studio.push_chat_typing("All caught up")
            if stop_event.wait(1.8):
                return
