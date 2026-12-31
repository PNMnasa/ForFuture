# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>


"""Animation preview: opens the real Studio UI with scripted events and no models.

Run: python -m experiments.ui_demos.animation_preview [--no-anim]
Keys: Space = replay the demo, Esc = quit.
"""

import sys
import tkinter as tk
from pathlib import Path
from typing import cast
lazy from collections.abc import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from source.shared.virtual_clock import VirtualClock
from source.ui.studio_ui import AICodingASMRStudio
lazy from source.environment.fake_env import VirtualWeather

CODE = "def greet(name):\n    return f'Hello, {name}!'\n"


class StubWeather:
    """Minimal stand-in for VirtualWeather (no audio, no files)."""

    def badge_text(self) -> str:
        """Return static weather badge text."""
        return "🌧 Rain · 18°C"


def build_script(studio: AICodingASMRStudio) -> list[tuple[int, Callable[[], object]]]:
    """Return (delay_ms_after_previous, callable) steps."""
    steps: list[tuple[int, Callable[[], object]]] = []

    def add(delay: int, fn: Callable[[], object]) -> None:
        steps.append((delay, fn))

    add(300, lambda: studio.push_role_badge("● @Coder: WRITING app.py", "#50FA7B"))
    add(100, lambda: studio.push_new_project("demo", ["app.py", "test_app.py"]))
    add(
        100,
        lambda: studio.push_set_tasks([("t1", "Write greet()"), ("t2", "Add tests")]),
    )
    add(200, lambda: studio.push_task_status("t1", "active"))
    for ch in CODE:
        add(60, lambda c=ch: studio.push_char(c))
    add(300, lambda: studio.push_task_status("t1", "done"))
    add(200, lambda: studio.push_role_badge("● @Reviewer: REVIEWING", "#FF79C6"))
    add(
        200,
        lambda: studio.push_chat_msg(
            "pair", "reviewer", "@Reviewer", "Looks good, add a test.", is_user=True,
        ),
    )
    add(900, lambda: studio.push_role_badge("● @Coder: PAUSED TO CHAT", "#8BE9FD"))
    add(
        200,
        lambda: studio.push_chat_msg(
            "pair", "coder", "@Coder", "On it!", is_user=True,
        ),
    )
    add(900, lambda: studio.push_role_badge("● @Coder: WRITING test_app.py", "#50FA7B"))
    add(400, lambda: studio.push_task_status("t2", "active"))
    add(900, lambda: studio.push_task_status("t2", "done"))
    return steps


def main() -> None:
    """Run the animation preview demo."""
    root = tk.Tk()
    studio = AICodingASMRStudio(
        root,
        VirtualClock(start_hour=1, start_minute=15),
        cast("VirtualWeather", cast("object", StubWeather())),
    )
    if "--no-anim" in sys.argv:
        studio.animator.enabled = False
    running = {"on": False}

    def play() -> None:
        if running["on"]:
            return
        running["on"] = True
        studio.push_term_clear()
        studio.push_chat_clear_pair()
        steps = build_script(studio)

        def run(i: int) -> None:
            if i >= len(steps):
                running["on"] = False
                return
            delay, fn = steps[i]

            def step() -> None:
                fn()
                run(i + 1)

            root.after(delay, step)

        run(0)

    root.bind("<space>", lambda _e: play())
    root.bind("<Escape>", lambda _e: root.destroy())
    root.after(500, play)
    root.mainloop()


if __name__ == "__main__":
    main()
