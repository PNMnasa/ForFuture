"""Bottom keycap ASMR on-screen display component."""

import tkinter as tk

from dova.client.ui.theme import SHIFT_CHARS


def format_key_display(ch: str) -> tuple[str, bool]:
    """Convert a pressed character into (display_text, is_shift)."""
    if ch == " ":
        return ("SPACE", False)
    if ch in ("\n", "\r"):
        return ("ENTER ↵", False)
    if ch == "\t":
        return ("TAB ⇥", False)
    if ch == "\b":
        return ("BKSP ⌫", False)
    if ch.isupper() or ch in SHIFT_CHARS:
        return (f"⇧ {ch.upper()}", True)
    return (ch.upper(), False)


class KeycapBar:
    """Three-slot recent keycap indicator with timed decay."""

    def __init__(self, root: tk.Tk) -> None:
        """Initialize the keycap bar."""
        self.root = root
        self.history: list[tuple[str, bool]] = []
        self.pop_timer: str | None = None

        self.frame = tk.Frame(root, bg="#121214", height=68)
        self.frame.pack(fill="x")
        self.frame.pack_propagate(False)  # noqa: FBT003 - boolean positional argument kept for call-site compatibility

        tk.Frame(self.frame, height=1, bg="#27272a").pack(fill="x")

        keys_container = tk.Frame(self.frame, bg="#121214")
        keys_container.pack(expand=True)

        self.cap_labels: list[tk.Label] = []
        for _ in range(3):
            lbl = tk.Label(
                keys_container,
                text="",
                font=("Consolas", 13, "bold"),
                bg="#121214",
                fg="#55555e",
                padx=14,
                pady=4,
            )
            lbl.pack(side="left", padx=6)
            self.cap_labels.append(lbl)

        self.reset()

    def reset(self) -> None:
        """Reset."""
        self.history.clear()
        self.render([("READY", False)])

    def record_key(self, ch: str) -> None:
        """Record key."""
        self.history.append(format_key_display(ch))
        if len(self.history) > 3:  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
            self.history.pop(0)

    def render_history(self) -> None:
        """Render history."""
        self.render(self.history)
        self._schedule_decay()

    def render(self, items: list[tuple[str, bool]]) -> None:
        """Render."""
        padded = [("", False)] * (3 - len(items)) + items[-3:]
        for idx, (text, is_shift) in enumerate(padded):
            lbl = self.cap_labels[idx]
            if not text:
                lbl.config(text="", bg="#121214", relief="flat", bd=0)
                continue

            if idx == 2:  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
                bg = "#2d2a1e" if is_shift else "#1f322e"
                fg = "#FFB86C" if is_shift else "#50FA7B"
                lbl.config(
                    text=text,
                    bg=bg,
                    fg=fg,
                    font=("Consolas", 14, "bold"),
                    relief="raised",
                    bd=2,
                )
            else:
                lbl.config(
                    text=text,
                    bg="#1e1e24",
                    fg="#71717a",
                    font=("Consolas", 12, "bold"),
                    relief="groove",
                    bd=1,
                )

    def _schedule_decay(self) -> None:
        if self.pop_timer:
            self.root.after_cancel(self.pop_timer)
        self.pop_timer = self.root.after(350, self._decay_one_key)

    def _decay_one_key(self) -> None:
        if not self.history:
            return
        self.history.pop(0)
        if self.history:
            self.render(self.history)
            self._schedule_decay()
            return
        self.render([("...", False)])

    def dispose(self) -> None:
        """Dispose."""
        if self.pop_timer:
            self.root.after_cancel(self.pop_timer)
        self.pop_timer = None
