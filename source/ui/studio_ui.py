import queue
import re
import time
import tkinter as tk

from source.environment.fake_env import VirtualWeather
from source.shared.virtual_clock import VirtualClock

SHIFT_CHARS = set('~!@#$%^&*()_+{}|:"<>?')

BUBBLE_STYLES = {
    "coder":    {"avatar": "CD", "av_bg": "#1f3d2e", "av_fg": "#50FA7B", "bubble_bg": "#1c2b24", "align": "right"},
    "reviewer": {"avatar": "RV", "av_bg": "#3b2c1a", "av_fg": "#FFB86C", "bubble_bg": "#26211b", "align": "left"},
    "pm":       {"avatar": "PM", "av_bg": "#381e30", "av_fg": "#FF79C6", "bubble_bg": "#241b22", "align": "left"},
    "intern":   {"avatar": "IN", "av_bg": "#1b313b", "av_fg": "#8BE9FD", "bubble_bg": "#1b2329", "align": "left"},
    "twitch":   {"avatar": "TW", "av_bg": "#2d1f47", "av_fg": "#B48AFF", "bubble_bg": "#201a2e", "align": "left"},
    "youtube":  {"avatar": "YT", "av_bg": "#3d1d1d", "av_fg": "#FF6B6B", "bubble_bg": "#291b1b", "align": "left"},
    "kick":     {"avatar": "KK", "av_bg": "#1c3318", "av_fg": "#53FC18", "bubble_bg": "#192617", "align": "left"},
    "x":        {"avatar": "𝕏",  "av_bg": "#27272a", "av_fg": "#f4f4f5", "bubble_bg": "#1c1c20", "align": "left"},
    "github":   {"avatar": "GH", "av_bg": "#24292f", "av_fg": "#e6edf3", "bubble_bg": "#1b1f24", "align": "left"},
}


class AICodingASMRStudio:
    """IDE 3 cột: Explorer & Tasks | Editor & Terminal | Messenger 2 kênh."""
    def __init__(self, root: tk.Tk, fake_clock: VirtualClock, weather: VirtualWeather):
        self.root = root
        self.fake_clock = fake_clock
        self.weather = weather
        self.root.title("AI Coding ASMR Studio — Fake Git & Dev Team")
        self.root.geometry("1360x760")
        self.root.configure(bg="#18181b")

        self.ui_queue = queue.SimpleQueue()
        self.history = []
        self.pop_timer = None
        self._poll_timer = None
        self._clock_timer = None
        self.project_files = []
        self.tasks = []
        self.current_ext = ".py"

        self.key_timestamps = []
        self.active_channel = "pair"
        self.unread = {"pair": False, "lounge": False}
        self.channels_ui = {}

        self._build_ide_ui()
        self._setup_syntax_tags()
        self.code_area.focus_set()
        self._poll_ui_queue()
        self._tick_fake_clock()
        self.root.bind("<Control-r>", self._on_reload_hotkey)

    def _on_reload_hotkey(self, event=None):
        """Ctrl+R: soft restart toàn phần (giữ model, reload code, dựng lại UI)."""
        from source.runtime import reload_app
        reload_app()
        return "break"

    def _build_ide_ui(self):
        # --- 1. Thanh Tab Bar trên cùng ---
        self.tab_bar = tk.Frame(self.root, bg="#121214", height=36)
        self.tab_bar.pack(fill="x")
        self.tab_bar.pack_propagate(False)

        self.tabs_container = tk.Frame(self.tab_bar, bg="#121214")
        self.tabs_container.pack(side="left", fill="y")

        # Cụm chỉ số giả lập bên phải Tab Bar: Role | WPM | Weather | Fake Clock
        self.clock_badge = tk.Label(
            self.tab_bar, text=self._clock_label(), font=("Consolas", 9),
            bg="#121214", fg="#a1a1aa", padx=12
        )
        self.clock_badge.pack(side="right")

        tk.Frame(self.tab_bar, width=1, bg="#27272a").pack(side="right", fill="y", pady=8)

        self.weather_badge = tk.Label(
            self.tab_bar, text=self.weather.badge_text(), font=("Consolas", 9),
            bg="#121214", fg="#BD93F9", padx=12
        )
        self.weather_badge.pack(side="right")

        tk.Frame(self.tab_bar, width=1, bg="#27272a").pack(side="right", fill="y", pady=8)

        self.wpm_badge = tk.Label(
            self.tab_bar, text="⚡ 0 WPM", font=("Consolas", 9, "bold"),
            bg="#121214", fg="#8BE9FD", padx=12
        )
        self.wpm_badge.pack(side="right")

        tk.Frame(self.tab_bar, width=1, bg="#27272a").pack(side="right", fill="y", pady=8)

        self.role_badge = tk.Label(
            self.tab_bar, text="● @Coder: READY", font=("Consolas", 9, "bold"),
            bg="#121214", fg="#50FA7B", padx=12
        )
        self.role_badge.pack(side="right")

        # --- 2. Thân chính 3 cột ---
        main_body = tk.Frame(self.root, bg="#1e1e24")
        main_body.pack(fill="both", expand=True)

        # CỘT 1: SIDEBAR (EXPLORER + TASKS)
        sidebar = tk.Frame(main_body, bg="#16161a", width=245)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        tk.Label(
            sidebar, text="EXPLORER", font=("Segoe UI", 8, "bold"),
            bg="#16161a", fg="#71717a", anchor="w", padx=14
        ).pack(fill="x", pady=(10, 4))

        self.project_title_lbl = tk.Label(
            sidebar, text="▾ WORKSPACE (main)", font=("Consolas", 10, "bold"),
            bg="#16161a", fg="#e4e4e7", anchor="w", padx=12, pady=3
        )
        self.project_title_lbl.pack(fill="x")

        self.files_list_frame = tk.Frame(sidebar, bg="#16161a")
        self.files_list_frame.pack(fill="x", pady=(2, 8))

        tk.Frame(sidebar, height=1, bg="#27272a").pack(fill="x", pady=4)

        task_header_frame = tk.Frame(sidebar, bg="#16161a")
        task_header_frame.pack(fill="x", padx=14, pady=(6, 4))

        tk.Label(
            task_header_frame, text="AGENT TASKS", font=("Segoe UI", 8, "bold"),
            bg="#16161a", fg="#71717a"
        ).pack(side="left")

        self.task_counter_lbl = tk.Label(
            task_header_frame, text="0/0", font=("Consolas", 8, "bold"),
            bg="#16161a", fg="#50FA7B"
        )
        self.task_counter_lbl.pack(side="right")

        self.tasks_list_frame = tk.Frame(sidebar, bg="#16161a")
        self.tasks_list_frame.pack(fill="both", expand=True, pady=2)

        tk.Frame(main_body, width=1, bg="#27272a").pack(side="left", fill="y")

        # CỘT 2: EDITOR + TERMINAL BASH
        center_pane = tk.Frame(main_body, bg="#1e1e24")
        center_pane.pack(side="left", fill="both", expand=True)

        editor_wrap = tk.Frame(center_pane, bg="#1e1e24")
        editor_wrap.pack(fill="both", expand=True)

        self.line_numbers = tk.Text(
            editor_wrap, width=4, padx=8, pady=14, takefocus=0, border=0,
            bg="#1e1e24", fg="#52525b", font=("Consolas", 12),
            state="disabled", cursor="arrow"
        )
        self.line_numbers.pack(side="left", fill="y")

        tk.Frame(editor_wrap, width=1, bg="#27272a").pack(side="left", fill="y")

        self.code_area = tk.Text(
            editor_wrap, padx=16, pady=14, border=0, wrap="word",
            bg="#1e1e24", fg="#f4f4f5", insertbackground="#50FA7B",
            insertwidth=3, font=("Consolas", 12), spacing1=2, spacing3=2
        )
        self.code_area.pack(side="left", fill="both", expand=True)
        self.code_area.bind("<Key>", lambda e: "break")

        # Terminal giả lập
        tk.Frame(center_pane, height=1, bg="#27272a").pack(fill="x")
        term_wrap = tk.Frame(center_pane, bg="#131316", height=150)
        term_wrap.pack(fill="x")
        term_wrap.pack_propagate(False)

        term_header = tk.Frame(term_wrap, bg="#131316")
        term_header.pack(fill="x", padx=12, pady=(6, 2))
        self.term_header_lbl = tk.Label(
            term_header, text="TERMINAL   bash · git:(main)", font=("Segoe UI", 8, "bold"),
            fg="#a1a1aa", bg="#131316"
        )
        self.term_header_lbl.pack(side="left")

        self.terminal_area = tk.Text(
            term_wrap, padx=14, pady=4, border=0, wrap="word",
            bg="#131316", fg="#d4d4d8", font=("Consolas", 10),
            insertbackground="#50FA7B", insertwidth=2
        )
        self.terminal_area.pack(fill="both", expand=True)
        self.terminal_area.bind("<Key>", lambda e: "break")
        self.terminal_area.tag_configure("prompt", foreground="#50FA7B", font=("Consolas", 10, "bold"))
        self.terminal_area.tag_configure("cmd", foreground="#8BE9FD")
        self.terminal_area.tag_configure("out", foreground="#71717a")
        self.terminal_area.tag_configure("git_hash", foreground="#FFB86C", font=("Consolas", 10, "bold"))
        self.terminal_area.tag_configure("git_msg", foreground="#e4e4e7")
        self.terminal_area.tag_configure("diff_add", foreground="#50FA7B")
        self.terminal_area.tag_configure("diff_del", foreground="#FF5555")
        self.terminal_area.tag_configure("graph", foreground="#FF79C6", font=("Consolas", 10, "bold"))

        tk.Frame(main_body, width=1, bg="#27272a").pack(side="left", fill="y")

        # CỘT 3: MESSENGER 2 KÊNH BÊN PHẢI
        msg_panel = tk.Frame(main_body, bg="#141418", width=340)
        msg_panel.pack(side="right", fill="y")
        msg_panel.pack_propagate(False)

        channel_bar = tk.Frame(msg_panel, bg="#121215", height=38)
        channel_bar.pack(fill="x")
        channel_bar.pack_propagate(False)

        self.btn_pair = tk.Button(
            channel_bar, text="🔒 #pair-dev (2)", font=("Segoe UI", 9, "bold"),
            bg="#1e1e26", fg="#50FA7B", relief="flat", bd=0, cursor="hand2",
            command=lambda: self._switch_channel("pair")
        )
        self.btn_pair.pack(side="left", fill="both", expand=True)

        self.btn_lounge = tk.Button(
            channel_bar, text="☕ #lounge (4)", font=("Segoe UI", 9),
            bg="#121215", fg="#71717a", relief="flat", bd=0, cursor="hand2",
            command=lambda: self._switch_channel("lounge")
        )
        self.btn_lounge.pack(side="left", fill="both", expand=True)

        self.channel_subtitle = tk.Label(
            msg_panel, text="  Direct Pair: @Coder & @Reviewer (Code & Git)",
            font=("Segoe UI", 8), bg="#18181d", fg="#a1a1aa", anchor="w", height=2
        )
        self.channel_subtitle.pack(fill="x")
        tk.Frame(msg_panel, height=1, bg="#27272a").pack(fill="x")

        self.channels_stack = tk.Frame(msg_panel, bg="#141418")
        self.channels_stack.pack(fill="both", expand=True)

        for ch_key in ("pair", "lounge"):
            wrap = tk.Frame(self.channels_stack, bg="#141418")
            canvas = tk.Canvas(wrap, bg="#141418", highlightthickness=0, bd=0)
            sb = tk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
            inner = tk.Frame(canvas, bg="#141418")

            inner.bind("<Configure>", lambda e, c=canvas: c.configure(scrollregion=c.bbox("all")))
            canvas.create_window((0, 0), window=inner, anchor="nw", width=322)
            canvas.configure(yscrollcommand=sb.set)

            canvas.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
            self.channels_ui[ch_key] = {"wrap": wrap, "canvas": canvas, "inner": inner}

        self.channels_ui["pair"]["wrap"].pack(fill="both", expand=True)

        tk.Frame(msg_panel, height=1, bg="#27272a").pack(fill="x")
        self.typing_indicator_lbl = tk.Label(
            msg_panel, text="  All caught up", font=("Segoe UI", 8, "italic"),
            bg="#18181d", fg="#71717a", anchor="w", height=2, padx=10
        )
        self.typing_indicator_lbl.pack(fill="x")

        # --- 3. Thanh Keycap ASMR ---
        bottom_bar = tk.Frame(self.root, bg="#121214", height=68)
        bottom_bar.pack(fill="x")
        bottom_bar.pack_propagate(False)

        tk.Frame(bottom_bar, height=1, bg="#27272a").pack(fill="x")

        keys_container = tk.Frame(bottom_bar, bg="#121214")
        keys_container.pack(expand=True)

        self.cap_labels = []
        for _ in range(3):
            lbl = tk.Label(
                keys_container, text="", font=("Consolas", 13, "bold"),
                bg="#121214", fg="#55555e", padx=14, pady=4
            )
            lbl.pack(side="left", padx=6)
            self.cap_labels.append(lbl)

        self._render_keys([("READY", False)])
        self._update_line_numbers()

    def _clock_label(self) -> str:
        """Nhãn đồng hồ trên tab-bar: giờ giả lập + tên phiên theo khung giờ."""
        hour, minute = self.fake_clock.current_time()
        if hour < 5:
            session = "Late Night Sprint"
        elif hour < 9:
            session = "Early Focus"
        else:
            session = "Deep Work"
        return f"🕒 {hour:02d}:{minute:02d} · {session}"

    def _tick_fake_clock(self):
        self.clock_badge.config(text=self._clock_label())
        self.weather_badge.config(text=self.weather.badge_text())
        now = time.time()
        self.key_timestamps = [t for t in self.key_timestamps if now - t <= 4.0]
        wpm = int((len(self.key_timestamps) / 5.0) * (60.0 / 4.0))
        self.wpm_badge.config(text=f"⚡ {wpm} WPM")
        self._clock_timer = self.root.after(1000, self._tick_fake_clock)

    def dispose(self):
        """Hủy các timer trước khi dựng lại UI trong một soft restart."""
        for timer in (self.pop_timer, self._poll_timer, self._clock_timer):
            if timer:
                self.root.after_cancel(timer)
        self.pop_timer = self._poll_timer = self._clock_timer = None

    def _switch_channel(self, channel: str):
        self.active_channel = channel
        self.unread[channel] = False

        for ch_key in ("pair", "lounge"):
            self.channels_ui[ch_key]["wrap"].pack_forget()
        self.channels_ui[channel]["wrap"].pack(fill="both", expand=True)

        if channel == "pair":
            self.channel_subtitle.config(text="  Direct Pair: @Coder & @Reviewer (Code & Git)")
        else:
            self.channel_subtitle.config(text="  Team Room: @Coder, @Reviewer, @PM, @Intern")

        self._refresh_channel_tabs()
        c = self.channels_ui[channel]["canvas"]
        c.update_idletasks()
        c.yview_moveto(1.0)

    def _refresh_channel_tabs(self):
        pair_dot = " ●" if self.unread["pair"] else ""
        lounge_dot = " ●" if self.unread["lounge"] else ""

        if self.active_channel == "pair":
            self.btn_pair.config(text=f"🔒 #pair-dev (2){pair_dot}", bg="#1e1e26", fg="#50FA7B", font=("Segoe UI", 9, "bold"))
            self.btn_lounge.config(text=f"☕ #lounge (4){lounge_dot}", bg="#121215", fg="#FF79C6" if self.unread["lounge"] else "#71717a", font=("Segoe UI", 9))
        else:
            self.btn_pair.config(text=f"🔒 #pair-dev (2){pair_dot}", bg="#121215", fg="#50FA7B" if self.unread["pair"] else "#71717a", font=("Segoe UI", 9))
            self.btn_lounge.config(text=f"☕ #lounge (4){lounge_dot}", bg="#1e1e26", fg="#FF79C6", font=("Segoe UI", 9, "bold"))

    def _setup_syntax_tags(self):
        self.code_area.tag_configure("keyword", foreground="#FF79C6", font=("Consolas", 12, "bold"))
        self.code_area.tag_configure("builtin", foreground="#8BE9FD")
        self.code_area.tag_configure("string", foreground="#F1FA8C")
        self.code_area.tag_configure("comment", foreground="#6272A4", font=("Consolas", 12, "italic"))
        self.code_area.tag_configure("number", foreground="#BD93F9")
        self.code_area.tag_configure("func_def", foreground="#50FA7B", font=("Consolas", 12, "bold"))
        self.code_area.tag_configure("md_h1", foreground="#FF79C6", font=("Consolas", 14, "bold"))
        self.code_area.tag_configure("md_h2", foreground="#8BE9FD", font=("Consolas", 13, "bold"))
        self.code_area.tag_configure("md_code", foreground="#50FA7B")
        self.code_area.tag_configure("md_bullet", foreground="#FFB86C", font=("Consolas", 12, "bold"))

    def _apply_syntax_highlighting(self):
        content = self.code_area.get("end-4l", "end-1c")
        start_index = self.code_area.index("end-4l")

        all_tags = ("keyword", "builtin", "string", "comment", "number", "func_def",
                    "md_h1", "md_h2", "md_code", "md_bullet")
        for tag in all_tags:
            self.code_area.tag_remove(tag, start_index, "end")

        if self.current_ext == ".md":
            patterns = [
                ("md_h1", r"^#\s+.*"),
                ("md_h2", r"^#{2,3}\s+.*"),
                ("md_code", r"`[^`]+`"),
                ("md_bullet", r"^\s*[-*]\s+"),
            ]
        else:
            patterns = [
                ("comment", r"#.*"),
                ("string", r"(\"\"\".*?\"\"\"|\'\'\'.*?\'\'\'|\".*?\"|\'.*?\')"),
                ("keyword", r"\b(def|class|return|if|elif|else|for|while|in|not|and|or|import|from|as|try|except|finally|with|yield|lambda|pass|break|continue|True|False|None|async|await|raise)\b"),
                ("builtin", r"\b(print|len|range|int|str|float|list|dict|set|tuple|enumerate|zip|map|filter|sum|min|max|abs|open|isinstance|dataclass|Enum)\b"),
                ("func_def", r"(?<=\bdef\s)\w+|(?<=\bclass\s)\w+"),
                ("number", r"\b\d+(\.\d+)?\b"),
            ]

        for tag, pattern in patterns:
            for match in re.finditer(pattern, content, flags=re.MULTILINE):
                s = f"{start_index}+{match.start()}c"
                e = f"{start_index}+{match.end()}c"
                self.code_area.tag_add(tag, s, e)

    def _update_line_numbers(self):
        lines = int(self.code_area.index("end-1c").split(".")[0])
        nums = "\n".join(str(i) for i in range(1, lines + 1))
        self.line_numbers.config(state="normal")
        self.line_numbers.delete("1.0", "end")
        self.line_numbers.insert("1.0", nums)
        self.line_numbers.config(state="disabled")
        self.line_numbers.yview_moveto(1.0)

    def _file_icon(self, filename: str) -> str:
        return "📘" if filename.endswith(".md") else "🐍"

    def _rebuild_explorer_and_tabs(self, active_file: str):
        for widget in self.files_list_frame.winfo_children():
            widget.destroy()

        rendered_dirs = set()
        for filepath in sorted(self.project_files, key=lambda p: ("/" not in p, p)):
            parts = filepath.split("/")
            for depth in range(len(parts) - 1):
                dir_path = "/".join(parts[:depth + 1])
                if dir_path in rendered_dirs:
                    continue
                rendered_dirs.add(dir_path)
                indent = "  " * depth
                tk.Label(
                    self.files_list_frame,
                    text=f" {indent}▾ 📁 {parts[depth]}",
                    font=("Consolas", 10, "bold"),
                    bg="#16161a", fg="#a1a1aa", anchor="w", padx=10, pady=2
                ).pack(fill="x")

            indent = "  " * (len(parts) - 1)
            base_name = parts[-1]
            is_active = (filepath == active_file)
            icon = self._file_icon(base_name)
            tk.Label(
                self.files_list_frame,
                text=f" {indent}  {icon} {base_name}",
                font=("Consolas", 10, "bold" if is_active else "normal"),
                bg="#27272f" if is_active else "#16161a",
                fg="#50FA7B" if is_active else "#d4d4d8",
                anchor="w", padx=10, pady=3
            ).pack(fill="x")

        for widget in self.tabs_container.winfo_children():
            widget.destroy()

        for filepath in self.project_files:
            base_name = filepath.split("/")[-1]
            is_active = (filepath == active_file)
            icon = self._file_icon(base_name)
            tab = tk.Label(
                self.tabs_container,
                text=f" {icon} {base_name} × ",
                font=("Segoe UI", 9, "bold" if is_active else "normal"),
                bg="#1e1e24" if is_active else "#121214",
                fg="#f4f4f5" if is_active else "#71717a",
                padx=8, pady=8
            )
            tab.pack(side="left")
            tk.Frame(self.tabs_container, width=1, bg="#27272a").pack(side="left", fill="y")

    def _render_tasks(self):
        for widget in self.tasks_list_frame.winfo_children():
            widget.destroy()

        done_count = sum(1 for t in self.tasks if t["status"] == "done")
        self.task_counter_lbl.config(text=f"{done_count}/{len(self.tasks)}")

        for t in self.tasks:
            status = t["status"]
            if status == "done":
                prefix, fg, bg, font = "☑", "#6272A4", "#16161a", ("Segoe UI", 9, "overstrike")
            elif status == "review":
                prefix, fg, bg, font = "↺", "#FF79C6", "#251e29", ("Segoe UI", 9, "bold")
            elif status == "active":
                prefix, fg, bg, font = "◉", "#FFB86C", "#232229", ("Segoe UI", 9, "bold")
            else:
                prefix, fg, bg, font = "☐", "#a1a1aa", "#16161a", ("Segoe UI", 9)

            lbl = tk.Label(
                self.tasks_list_frame,
                text=f" {prefix}  {t['label']}",
                font=font, fg=fg, bg=bg,
                anchor="w", justify="left", wraplength=215,
                padx=12, pady=4
            )
            lbl.pack(fill="x")

    def _add_messenger_bubble(self, channel: str, role_key: str, sender_name: str, message: str, auto_focus: bool = False):
        ui = self.channels_ui[channel]
        inner = ui["inner"]
        canvas = ui["canvas"]

        children = inner.winfo_children()
        if len(children) > 35:
            children[0].destroy()

        st = BUBBLE_STYLES.get(role_key, BUBBLE_STYLES["intern"])
        fake_time_str = self.fake_clock.now_hhmm()

        row = tk.Frame(inner, bg="#141418")
        row.pack(fill="x", padx=8, pady=4)

        if st["align"] == "right":
            bubble = tk.Frame(row, bg=st["bubble_bg"], highlightbackground="#2e4a3c", highlightthickness=1)
            bubble.pack(side="right", padx=(32, 0))

            tk.Label(
                bubble, text=f"{sender_name} · {fake_time_str}",
                font=("Segoe UI", 7, "bold"), bg=st["bubble_bg"], fg=st["av_fg"], anchor="e"
            ).pack(fill="x", padx=8, pady=(3, 1))

            tk.Label(
                bubble, text=message, font=("Segoe UI", 9),
                bg=st["bubble_bg"], fg="#f4f4f5", justify="left",
                wraplength=230, anchor="w"
            ).pack(fill="x", padx=8, pady=(0, 5))
        else:
            av = tk.Label(
                row, text=st["avatar"], font=("Consolas", 8, "bold"),
                bg=st["av_bg"], fg=st["av_fg"], width=3, height=1, pady=4
            )
            av.pack(side="left", anchor="n", padx=(0, 6), pady=2)

            bubble = tk.Frame(row, bg=st["bubble_bg"], highlightbackground="#2a2a32", highlightthickness=1)
            bubble.pack(side="left", fill="x", expand=True, padx=(0, 12))

            tk.Label(
                bubble, text=f"{sender_name} · {fake_time_str}",
                font=("Segoe UI", 7, "bold"), bg=st["bubble_bg"], fg=st["av_fg"], anchor="w"
            ).pack(fill="x", padx=8, pady=(3, 1))

            tk.Label(
                bubble, text=message, font=("Segoe UI", 9),
                bg=st["bubble_bg"], fg="#e4e4e7", justify="left",
                wraplength=225, anchor="w"
            ).pack(fill="x", padx=8, pady=(0, 5))

        if auto_focus and self.active_channel != channel:
            self._switch_channel(channel)
        elif self.active_channel != channel:
            self.unread[channel] = True
            self._refresh_channel_tabs()

        canvas.update_idletasks()
        canvas.yview_moveto(1.0)

    # --- Các hàm đẩy sự kiện an toàn sang UI ---
    def push_role_badge(self, text: str, color: str = "#50FA7B"):
        self.ui_queue.put_nowait(("ROLE_BADGE", (text, color)))

    def push_branch_update(self, proj_name: str, branch: str):
        self.ui_queue.put_nowait(("SET_BRANCH", (proj_name, branch)))

    def push_new_project(self, project_name: str, filenames: list):
        self.ui_queue.put_nowait(("NEW_PROJECT", (project_name, filenames)))

    def push_set_tasks(self, task_list: list):
        self.ui_queue.put_nowait(("SET_TASKS", task_list))

    def push_task_status(self, task_id: str, status: str, new_label: str | None = None):
        self.ui_queue.put_nowait(("TASK_STATUS", (task_id, status, new_label)))

    def push_add_file_to_tree(self, filepath: str):
        self.ui_queue.put_nowait(("ADD_FILE", filepath))

    def push_switch_file(self, filepath: str):
        self.ui_queue.put_nowait(("SWITCH_FILE", filepath))

    def push_char(self, ch: str, display_key: str | None = None):
        self.ui_queue.put_nowait(("CHAR", (ch, display_key if display_key is not None else ch)))

    def push_backspace(self, count: int = 1):
        """Remove trailing characters in the editor and display BKSP on the keycap bar."""
        self.ui_queue.put_nowait(("BACKSPACE", max(1, count)))

    def push_term_line(self, text: str, tag: str = "out"):
        self.ui_queue.put_nowait(("TERM_LINE", (text, tag)))

    def push_term_char(self, ch: str, tag: str = "cmd", show_key: bool = True):
        self.ui_queue.put_nowait(("TERM_CHAR", (ch, tag, show_key)))

    def push_term_clear(self):
        self.ui_queue.put_nowait(("TERM_CLEAR", None))

    def push_chat_msg(self, channel: str, role_key: str, sender_name: str, message: str, auto_focus: bool = False):
        self.ui_queue.put_nowait(("CHAT_MSG", (channel, role_key, sender_name, message, auto_focus)))

    def push_chat_typing(self, text: str):
        self.ui_queue.put_nowait(("CHAT_TYPING", text))

    def push_chat_clear_pair(self):
        self.ui_queue.put_nowait(("CHAT_CLEAR_PAIR", None))

    def format_key_display(self, ch: str):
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

    def _render_keys(self, items):
        padded = [("", False)] * (3 - len(items)) + items[-3:]
        for idx, (text, is_shift) in enumerate(padded):
            lbl = self.cap_labels[idx]
            if not text:
                lbl.config(text="", bg="#121214", relief="flat", bd=0)
                continue

            if idx == 2:
                bg = "#2d2a1e" if is_shift else "#1f322e"
                fg = "#FFB86C" if is_shift else "#50FA7B"
                lbl.config(text=text, bg=bg, fg=fg, font=("Consolas", 14, "bold"), relief="raised", bd=2)
            else:
                lbl.config(text=text, bg="#1e1e24", fg="#71717a", font=("Consolas", 12, "bold"), relief="groove", bd=1)

    def _schedule_decay(self):
        if self.pop_timer:
            self.root.after_cancel(self.pop_timer)
        self.pop_timer = self.root.after(350, self._decay_one_key)

    def _decay_one_key(self):
        if not self.history:
            return
        self.history.pop(0)
        if self.history:
            self._render_keys(self.history)
            self._schedule_decay()
            return
        self._render_keys([("...", False)])

    def _poll_ui_queue(self):
        key_updated = False
        text_updated = False

        while not self.ui_queue.empty():
            try:
                event_type, payload = self.ui_queue.get_nowait()
                if event_type == "ROLE_BADGE":
                    text, color = payload
                    self.role_badge.config(text=text, fg=color)
                elif event_type == "SET_BRANCH":
                    p_name, br = payload
                    br_color = "#50FA7B" if br == "main" else "#FFB86C"
                    self.project_title_lbl.config(text=f"▾ {p_name.upper()} ({br})", fg=br_color)
                    self.term_header_lbl.config(text=f"TERMINAL   bash · git:({br})", fg=br_color)
                elif event_type == "NEW_PROJECT":
                    proj_name, filenames = payload
                    self.project_files = list(filenames)
                    self.project_title_lbl.config(text=f"▾ {proj_name.upper()} (main)", fg="#e4e4e7")
                    self._rebuild_explorer_and_tabs(filenames[0] if filenames else "")
                    # Dự án mới: xóa code/file cũ trước khi AI bắt đầu gõ file đầu tiên.
                    self.code_area.delete("1.0", "end")
                    self.history.clear()
                    self.key_timestamps.clear()
                    self.current_ext = ".py"
                    self._render_keys([("READY", False)])
                    text_updated = True
                elif event_type == "SET_TASKS":
                    self.tasks = [{"id": tid, "label": lbl, "status": "pending"} for tid, lbl in payload]
                    self._render_tasks()
                elif event_type == "TASK_STATUS":
                    tid, new_status, new_label = payload
                    for t in self.tasks:
                        if t["id"] == tid:
                            t["status"] = new_status
                            if new_label:
                                t["label"] = new_label
                            break
                    self._render_tasks()
                elif event_type == "ADD_FILE":
                    if payload not in self.project_files:
                        self.project_files.append(payload)
                        self._rebuild_explorer_and_tabs(self.project_files[0])
                elif event_type == "SWITCH_FILE":
                    fname = payload
                    self.current_ext = ".md" if fname.endswith(".md") else ".py"
                    self._rebuild_explorer_and_tabs(fname)
                    self.code_area.delete("1.0", "end")
                    self.history.clear()
                    self.key_timestamps.clear()
                    self._render_keys([("READY", False)])
                    text_updated = True
                elif event_type == "CHAR":
                    ch, key_for_osd = payload
                    self.code_area.insert("end", ch)
                    self.key_timestamps.append(time.time())
                    text_updated = True
                    if key_for_osd:
                        self.history.append(self.format_key_display(key_for_osd))
                        if len(self.history) > 3:
                            self.history.pop(0)
                        key_updated = True
                elif event_type == "BACKSPACE":
                    count = payload
                    current_len = len(self.code_area.get("1.0", "end-1c"))
                    to_delete = min(count, current_len)
                    if to_delete > 0:
                        self.code_area.delete(f"end-{to_delete + 1}c", "end-1c")
                        self.key_timestamps.append(time.time())
                        text_updated = True
                        self.history.append(self.format_key_display("\b"))
                        if len(self.history) > 3:
                            self.history.pop(0)
                        key_updated = True
                elif event_type == "TERM_CLEAR":
                    self.terminal_area.delete("1.0", "end")
                elif event_type == "TERM_LINE":
                    text, tag = payload
                    self.terminal_area.insert("end", text, tag)
                    self.terminal_area.see("end")
                elif event_type == "TERM_CHAR":
                    ch, tag, show_key = payload
                    self.terminal_area.insert("end", ch, tag)
                    self.terminal_area.see("end")
                    if show_key and ch:
                        self.key_timestamps.append(time.time())
                        self.history.append(self.format_key_display(ch))
                        if len(self.history) > 3:
                            self.history.pop(0)
                        key_updated = True
                elif event_type == "CHAT_CLEAR_PAIR":
                    for w in self.channels_ui["pair"]["inner"].winfo_children():
                        w.destroy()
                elif event_type == "CHAT_TYPING":
                    self.typing_indicator_lbl.config(text=f"  {payload}")
                elif event_type == "CHAT_MSG":
                    channel, role_key, sender_name, message, auto_focus = payload
                    self._add_messenger_bubble(channel, role_key, sender_name, message, auto_focus)
            except queue.Empty:
                break

        if text_updated:
            self.code_area.see("end")
            self.code_area.mark_set("insert", "end")
            self.code_area.focus_set()
            self._apply_syntax_highlighting()
            self._update_line_numbers()

        if key_updated:
            self._render_keys(self.history)
            self._schedule_decay()

        self._poll_timer = self.root.after(15, self._poll_ui_queue)
