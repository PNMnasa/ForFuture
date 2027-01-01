"""Right-hand two-channel messenger pane (#pair-dev and #lounge)."""

import tkinter as tk
from typing import TypedDict

from dova.client.ui.theme import BUBBLE_STYLES
from dova.client.ui.tk_utils import yview_command
lazy from dova.shared.virtual_clock import VirtualClock


class ChannelUI(TypedDict):
    """Widget bundle for one chat channel."""

    wrap: tk.Frame
    canvas: tk.Canvas
    inner: tk.Frame


class MessengerPane:
    """Scrollable chat panel with unread indicators and typing status bar."""

    def __init__(self, parent: tk.Misc, fake_clock: VirtualClock) -> None:
        """Initialize the messenger pane."""
        self.fake_clock = fake_clock
        self.active_channel = "pair"
        self.unread = {"pair": False, "lounge": False}
        self.channels_ui: dict[str, ChannelUI] = {}

        self.frame = tk.Frame(parent, bg="#141418", width=340)
        self.frame.pack(side="right", fill="y")
        self.frame.pack_propagate(False)  # noqa: FBT003 - boolean positional argument kept for call-site compatibility

        channel_bar = tk.Frame(self.frame, bg="#121215", height=38)
        channel_bar.pack(fill="x")
        channel_bar.pack_propagate(False)  # noqa: FBT003 - boolean positional argument kept for call-site compatibility

        self.btn_pair = tk.Button(
            channel_bar,
            text="🔒 #pair-dev (2)",
            font=("Segoe UI", 9, "bold"),
            bg="#1e1e26",
            fg="#50FA7B",
            relief="flat",
            bd=0,
            cursor="hand2",
            command=lambda: self.switch_channel("pair"),
        )
        self.btn_pair.pack(side="left", fill="both", expand=True)

        self.btn_lounge = tk.Button(
            channel_bar,
            text="☕ #lounge (4)",
            font=("Segoe UI", 9),
            bg="#121215",
            fg="#71717a",
            relief="flat",
            bd=0,
            cursor="hand2",
            command=lambda: self.switch_channel("lounge"),
        )
        self.btn_lounge.pack(side="left", fill="both", expand=True)

        self.channel_subtitle = tk.Label(
            self.frame,
            text="  Direct Pair: @Coder & @Reviewer (Code & Git)",
            font=("Segoe UI", 8),
            bg="#18181d",
            fg="#a1a1aa",
            anchor="w",
            height=2,
        )
        self.channel_subtitle.pack(fill="x")
        tk.Frame(self.frame, height=1, bg="#27272a").pack(fill="x")

        self.channels_stack = tk.Frame(self.frame, bg="#141418")
        self.channels_stack.pack(fill="both", expand=True)

        for ch_key in ("pair", "lounge"):
            wrap = tk.Frame(self.channels_stack, bg="#141418")
            canvas = tk.Canvas(wrap, bg="#141418", highlightthickness=0, bd=0)
            sb = tk.Scrollbar(wrap, orient="vertical", command=yview_command(canvas))
            inner = tk.Frame(canvas, bg="#141418")

            def _on_configure(_e: tk.Event[tk.Misc], c: tk.Canvas = canvas) -> None:
                c.configure(scrollregion=c.bbox("all"))

            inner.bind("<Configure>", _on_configure)
            canvas.create_window((0, 0), window=inner, anchor="nw", width=322)
            canvas.configure(yscrollcommand=sb.set)

            canvas.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
            self.channels_ui[ch_key] = {"wrap": wrap, "canvas": canvas, "inner": inner}

        self.channels_ui["pair"]["wrap"].pack(fill="both", expand=True)

        tk.Frame(self.frame, height=1, bg="#27272a").pack(fill="x")
        self.typing_indicator_lbl = tk.Label(
            self.frame,
            text="  All caught up",
            font=("Segoe UI", 8, "italic"),
            bg="#18181d",
            fg="#71717a",
            anchor="w",
            height=2,
            padx=10,
        )
        self.typing_indicator_lbl.pack(fill="x")

    def switch_channel(self, channel: str) -> None:
        """Switch channel."""
        self.active_channel = channel
        self.unread[channel] = False

        for ch_key in ("pair", "lounge"):
            self.channels_ui[ch_key]["wrap"].pack_forget()
        self.channels_ui[channel]["wrap"].pack(fill="both", expand=True)

        if channel == "pair":
            self.channel_subtitle.config(
                text="  Direct Pair: @Coder & @Reviewer (Code & Git)",
            )
        else:
            self.channel_subtitle.config(
                text="  Team Room: @Coder, @Reviewer, @PM, @Intern",
            )

        self._refresh_channel_tabs()
        canvas = self.channels_ui[channel]["canvas"]
        canvas.update_idletasks()
        canvas.yview_moveto(1.0)

    def _refresh_channel_tabs(self) -> None:
        pair_dot = " ●" if self.unread["pair"] else ""
        lounge_dot = " ●" if self.unread["lounge"] else ""

        if self.active_channel == "pair":
            self.btn_pair.config(
                text=f"🔒 #pair-dev (2){pair_dot}",
                bg="#1e1e26",
                fg="#50FA7B",
                font=("Segoe UI", 9, "bold"),
            )
            self.btn_lounge.config(
                text=f"☕ #lounge (4){lounge_dot}",
                bg="#121215",
                fg="#FF79C6" if self.unread["lounge"] else "#71717a",
                font=("Segoe UI", 9),
            )
        else:
            self.btn_pair.config(
                text=f"🔒 #pair-dev (2){pair_dot}",
                bg="#121215",
                fg="#50FA7B" if self.unread["pair"] else "#71717a",
                font=("Segoe UI", 9),
            )
            self.btn_lounge.config(
                text=f"☕ #lounge (4){lounge_dot}",
                bg="#1e1e26",
                fg="#FF79C6",
                font=("Segoe UI", 9, "bold"),
            )

    def add_bubble(
        self,
        channel: str,
        role_key: str,
        sender_name: str,
        message: str,
        auto_focus: bool = False,  # noqa: FBT001, FBT002 - boolean positional parameter kept for call-site compatibility; boolean positional parameter kept for call-site compatibility
    ) -> None:
        """Add bubble."""
        ui = self.channels_ui[channel]
        inner = ui["inner"]
        canvas = ui["canvas"]

        children = inner.winfo_children()
        if len(children) > 35:  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
            children[0].destroy()

        st = BUBBLE_STYLES.get(role_key, BUBBLE_STYLES["intern"])
        fake_time_str = self.fake_clock.now_hhmm()

        row = tk.Frame(inner, bg="#141418")
        row.pack(fill="x", padx=8, pady=4)

        if st["align"] == "right":
            bubble = tk.Frame(
                row,
                bg=st["bubble_bg"],
                highlightbackground="#2e4a3c",
                highlightthickness=1,
            )
            bubble.pack(side="right", padx=(32, 0))

            tk.Label(
                bubble,
                text=f"{sender_name} · {fake_time_str}",
                font=("Segoe UI", 7, "bold"),
                bg=st["bubble_bg"],
                fg=st["av_fg"],
                anchor="e",
            ).pack(fill="x", padx=8, pady=(3, 1))

            tk.Label(
                bubble,
                text=message,
                font=("Segoe UI", 9),
                bg=st["bubble_bg"],
                fg="#f4f4f5",
                justify="left",
                wraplength=230,
                anchor="w",
            ).pack(fill="x", padx=8, pady=(0, 5))
        else:
            av = tk.Label(
                row,
                text=st["avatar"],
                font=("Consolas", 8, "bold"),
                bg=st["av_bg"],
                fg=st["av_fg"],
                width=3,
                height=1,
                pady=4,
            )
            av.pack(side="left", anchor="n", padx=(0, 6), pady=2)

            bubble = tk.Frame(
                row,
                bg=st["bubble_bg"],
                highlightbackground="#2a2a32",
                highlightthickness=1,
            )
            bubble.pack(side="left", fill="x", expand=True, padx=(0, 12))

            tk.Label(
                bubble,
                text=f"{sender_name} · {fake_time_str}",
                font=("Segoe UI", 7, "bold"),
                bg=st["bubble_bg"],
                fg=st["av_fg"],
                anchor="w",
            ).pack(fill="x", padx=8, pady=(3, 1))

            tk.Label(
                bubble,
                text=message,
                font=("Segoe UI", 9),
                bg=st["bubble_bg"],
                fg="#e4e4e7",
                justify="left",
                wraplength=225,
                anchor="w",
            ).pack(fill="x", padx=8, pady=(0, 5))

        if auto_focus and self.active_channel != channel:
            self.switch_channel(channel)
        elif self.active_channel != channel:
            self.unread[channel] = True
            self._refresh_channel_tabs()

        canvas.update_idletasks()
        canvas.yview_moveto(1.0)

    def clear_pair(self) -> None:
        """Clear pair."""
        for w in self.channels_ui["pair"]["inner"].winfo_children():
            w.destroy()

    def set_typing(self, text: str) -> None:
        """Set typing."""
        self.typing_indicator_lbl.config(text=f"  {text}")
