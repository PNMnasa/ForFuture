"""Main three-column Studio IDE orchestrating UI components and the thread-safe event queue."""

import contextlib
import queue
import time
import tkinter as tk
from typing import cast

from dova.client.ui.animator import Animator, lerp_color
from dova.client.ui.browser_pane import BrowserPane
from dova.client.ui.editor_pane import EditorPane
from dova.client.ui.keycap_bar import KeycapBar
from dova.client.ui.messenger_pane import MessengerPane
from dova.client.ui.sidebar import SidebarPanel
from dova.client.ui.tab_bar import TopTabBar
from dova.client.ui.terminal_pane import TerminalPane
lazy from dova.environment.fake_env import VirtualWeather
lazy from dova.integrations.browser_lookup import BrowserLookupResult
lazy from dova.shared.virtual_clock import VirtualClock


class AICodingASMRStudio:
    """IDE 3 cột: Explorer & Tasks | Editor & Terminal | Messenger 2 kênh."""

    def __init__(
        self,
        root: tk.Tk,
        fake_clock: VirtualClock,
        weather: VirtualWeather,
    ) -> None:
        """Initialize the AI Coding ASMR studio."""
        self.root = root
        self.fake_clock = fake_clock
        self.weather = weather
        self.root.title("AI Coding ASMR Studio - Fake Git & Dev Team")
        self.root.geometry("1360x760")
        self.root.configure(bg="#18181b")

        self.ui_queue: queue.SimpleQueue[tuple[str, object]] = queue.SimpleQueue()
        self._poll_timer: str | None = None
        self._clock_timer: str | None = None
        self.project_files: list[str] = []
        self.tasks: list[dict[str, str]] = []
        self.key_timestamps: list[float] = []
        self._disposed = False
        self._reload_after_id: str | None = None

        self.animator = Animator(self.root)
        self._role_color = "#50FA7B"

        self._build_ide_ui()
        self.editor.focus()
        self._poll_ui_queue()
        self._tick_fake_clock()
        self.root.bind("<Control-r>", self._on_reload_hotkey)

    def _on_reload_hotkey(self, _event: object = None) -> str:
        """Ctrl+R: soft restart toàn phần (giữ model, reload code, dựng lại UI)."""
        from dova.runtime import reload_app  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable

        reload_app()
        return "break"

    def _build_ide_ui(self) -> None:
        # 1. Top tab bar
        self.tab_bar = TopTabBar(
            self.root,
            clock_text=self._clock_label(),
            weather_text=self.weather.badge_text(),
        )

        # 2. Three-column body
        main_body = tk.Frame(self.root, bg="#1e1e24")
        main_body.pack(fill="both", expand=True)

        self.sidebar = SidebarPanel(main_body)
        tk.Frame(main_body, width=1, bg="#27272a").pack(side="left", fill="y")

        center_pane = tk.Frame(main_body, bg="#1e1e24")
        center_pane.pack(side="left", fill="both", expand=True)

        view_bar = tk.Frame(center_pane, bg="#16161b", height=30)
        view_bar.pack(fill="x")
        view_bar.pack_propagate(False)  # noqa: FBT003 - boolean positional argument kept for call-site compatibility
        self.active_center_view = "editor"

        self.btn_view_editor = tk.Button(
            view_bar,
            text="⌨ Code Editor",
            font=("Segoe UI", 8, "bold"),
            bg="#1e1e24",
            fg="#50FA7B",
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=12,
            command=lambda: self._switch_center_view("editor"),
        )
        self.btn_view_editor.pack(side="left", fill="y")

        self.btn_view_browser = tk.Button(
            view_bar,
            text="🌐 Browser Lookup",
            font=("Segoe UI", 8),
            bg="#16161b",
            fg="#71717a",
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=12,
            command=lambda: self._switch_center_view("browser"),
        )
        self.btn_view_browser.pack(side="left", fill="y")

        self.btn_accounts = tk.Button(
            view_bar,
            text="🔗 Accounts",
            font=("Segoe UI", 8, "bold"),
            bg="#16161b",
            fg="#FFB86C",
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=12,
            command=self._open_accounts_dialog,
        )
        self.btn_accounts.pack(side="right", fill="y")

        tk.Frame(center_pane, height=1, bg="#27272a").pack(fill="x")

        self.center_stack = tk.Frame(center_pane, bg="#1e1e24")
        self.center_stack.pack(fill="both", expand=True)
        self.editor = EditorPane(self.center_stack)
        self.browser = BrowserPane(self.center_stack)
        self.terminal = TerminalPane(center_pane)

        tk.Frame(main_body, width=1, bg="#27272a").pack(side="left", fill="y")
        self.messenger = MessengerPane(main_body, self.fake_clock)

        # 3. Bottom ASMR keycap bar
        self.keycap_bar = KeycapBar(self.root)

    def _clock_label(self) -> str:
        """Nhãn đồng hồ trên tab-bar: giờ giả lập + tên phiên theo khung giờ."""
        hour, minute = self.fake_clock.current_time()
        if hour < 5:  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
            session = "Late Night Sprint"
        elif hour < 9:  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
            session = "Early Focus"
        else:
            session = "Deep Work"
        return f"🕒 {hour:02d}:{minute:02d} · {session}"

    def _fade_role_badge(self, text: str, color: str) -> None:
        """Cross-fade the role badge color instead of snapping."""
        start = self._role_color
        self._role_color = color
        self.tab_bar.set_role(text, start)
        self.animator.animate(
            "role_badge",
            250,
            lambda t: self.tab_bar.set_role(text, lerp_color(start, color, t)),
        )

    def _tick_fake_clock(self) -> None:
        self.tab_bar.set_clock(self._clock_label())
        self.tab_bar.set_weather(self.weather.badge_text())
        now = time.time()
        self.key_timestamps = [t for t in self.key_timestamps if now - t <= 4.0]  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
        wpm = int((len(self.key_timestamps) / 5.0) * (60.0 / 4.0))
        self.tab_bar.set_wpm(wpm)
        self._clock_timer = self.root.after(1000, self._tick_fake_clock)

    def dispose(self) -> None:
        """Hủy các timer trước khi dựng lại UI trong một soft restart."""
        self._disposed = True
        self.keycap_bar.dispose()
        self.animator.cancel_all()
        for timer in (self._poll_timer, self._clock_timer, self._reload_after_id):
            if timer:
                with contextlib.suppress(tk.TclError):
                    self.root.after_cancel(timer)
        self._poll_timer = self._clock_timer = self._reload_after_id = None

    def _refresh_runtime_accounts(self, _platform: str) -> None:
        from dova.runtime import get_runtime  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable

        runtime = get_runtime()
        if runtime is not None:
            runtime.refresh_integrations()

    def _open_accounts_dialog(self) -> None:
        from dova.manager.ui.dialog import AccountsDialog  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable
        from dova.runtime import get_runtime  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable

        runtime = get_runtime()
        manager = runtime.services.account_manager if runtime is not None else None
        on_change = self._refresh_runtime_accounts if runtime is not None else None
        AccountsDialog(self.root, manager=manager, on_change=on_change)

    def _switch_center_view(self, view: str) -> None:
        self.active_center_view = view
        if view == "browser":
            self.editor.frame.pack_forget()
            self.browser.frame.pack(fill="both", expand=True)
            self.btn_view_browser.config(
                bg="#1e1e24",
                fg="#8BE9FD",
                font=("Segoe UI", 8, "bold"),
            )
            self.btn_view_editor.config(
                bg="#16161b",
                fg="#71717a",
                font=("Segoe UI", 8),
            )
        else:
            self.browser.frame.pack_forget()
            self.editor.frame.pack(fill="both", expand=True)
            self.btn_view_editor.config(
                bg="#1e1e24",
                fg="#50FA7B",
                font=("Segoe UI", 8, "bold"),
            )
            self.btn_view_browser.config(
                bg="#16161b",
                fg="#71717a",
                font=("Segoe UI", 8),
            )

    def _rebuild_explorer_and_tabs(self, active_file: str) -> None:
        self.sidebar.rebuild_files(self.project_files, active_file)
        self.tab_bar.rebuild_tabs(self.project_files, active_file)

    # --- Thread-safe queue producers called by worker threads ---
    def push_role_badge(self, text: str, color: str = "#50FA7B") -> None:
        """Push role badge."""
        self.ui_queue.put_nowait(("ROLE_BADGE", (text, color)))

    def push_branch_update(self, proj_name: str, branch: str) -> None:
        """Push branch update."""
        self.ui_queue.put_nowait(("SET_BRANCH", (proj_name, branch)))

    def push_new_project(self, project_name: str, filenames: list[str]) -> None:
        """Push new project."""
        self.ui_queue.put_nowait(("NEW_PROJECT", (project_name, filenames)))

    def push_set_tasks(self, task_list: list[tuple[str, str]]) -> None:
        """Push set tasks."""
        self.ui_queue.put_nowait(("SET_TASKS", task_list))

    def push_task_status(
        self,
        task_id: str,
        status: str,
        new_label: str | None = None,
    ) -> None:
        """Push task status."""
        self.ui_queue.put_nowait(("TASK_STATUS", (task_id, status, new_label)))

    def push_add_file_to_tree(self, filepath: str) -> None:
        """Push add file to tree."""
        self.ui_queue.put_nowait(("ADD_FILE", filepath))

    def push_switch_file(self, filepath: str) -> None:
        """Push switch file."""
        self.ui_queue.put_nowait(("SWITCH_FILE", filepath))

    def push_char(self, ch: str, display_key: str | None = None) -> None:
        """Push char."""
        self.ui_queue.put_nowait(
            ("CHAR", (ch, display_key if display_key is not None else ch)),
        )

    def push_backspace(self, count: int = 1) -> None:
        """Remove trailing characters in the editor and display BKSP on the keycap bar."""
        self.ui_queue.put_nowait(("BACKSPACE", max(1, count)))

    def push_term_line(self, text: str, tag: str = "out") -> None:
        """Push term line."""
        self.ui_queue.put_nowait(("TERM_LINE", (text, tag)))

    def push_term_char(self, ch: str, tag: str = "cmd", show_key: bool = True) -> None:  # noqa: FBT001, FBT002 - boolean positional parameter kept for call-site compatibility; boolean positional parameter kept for call-site compatibility
        """Push term char."""
        self.ui_queue.put_nowait(("TERM_CHAR", (ch, tag, show_key)))

    def push_term_clear(self) -> None:
        """Push term clear."""
        self.ui_queue.put_nowait(("TERM_CLEAR", None))

    def push_chat_msg(
        self,
        channel: str,
        role_key: str,
        sender_name: str,
        message: str,
        auto_focus: bool = False,  # noqa: FBT001, FBT002 - boolean positional parameter kept for call-site compatibility; boolean positional parameter kept for call-site compatibility
    ) -> None:
        """Push chat msg."""
        self.ui_queue.put_nowait(
            ("CHAT_MSG", (channel, role_key, sender_name, message, auto_focus)),
        )

    def push_chat_typing(self, text: str) -> None:
        """Push chat typing."""
        self.ui_queue.put_nowait(("CHAT_TYPING", text))

    def push_chat_clear_pair(self) -> None:
        """Push chat clear pair."""
        self.ui_queue.put_nowait(("CHAT_CLEAR_PAIR", None))

    def push_browser_searching(self, query: str, url: str) -> None:
        """Push browser searching."""
        self.ui_queue.put_nowait(("BROWSER_SEARCHING", (query, url)))

    def push_browser_results(
        self,
        query: str,
        results: list[BrowserLookupResult],
        preview_text: str = "",
    ) -> None:
        """Push browser results."""
        self.ui_queue.put_nowait(("BROWSER_RESULTS", (query, results, preview_text)))

    def push_browser_clear(self) -> None:
        """Push browser clear."""
        self.ui_queue.put_nowait(("BROWSER_CLEAR", None))

    def push_reload_request(self) -> None:
        """Ask the Tk main thread to run a soft reload (safe from worker threads)."""
        self.ui_queue.put_nowait(("RELOAD", None))

    def _poll_ui_queue(self) -> None:  # noqa: C901, PLR0912, PLR0915 - complexity kept to avoid a risky refactor of streaming logic; branch structure kept to avoid a risky refactor; statement count kept to avoid a risky refactor
        key_updated = False
        text_updated = False
        reload_requested = False

        while not self.ui_queue.empty():
            try:
                event_type, payload = self.ui_queue.get_nowait()
                if event_type == "ROLE_BADGE":
                    text, color = cast("tuple[str, str]", payload)
                    self._fade_role_badge(text, color)
                elif event_type == "SET_BRANCH":
                    p_name, br = cast("tuple[str, str]", payload)
                    br_color = "#50FA7B" if br == "main" else "#FFB86C"
                    self.sidebar.set_project_title(p_name, br, br_color)
                    self.terminal.set_branch(br, br_color)
                elif event_type == "NEW_PROJECT":
                    proj_name, filenames = cast("tuple[str, list[str]]", payload)
                    self.project_files = list(filenames)
                    self.sidebar.set_project_title(proj_name, "main", "#e4e4e7")
                    self._rebuild_explorer_and_tabs(filenames[0] if filenames else "")
                    self._switch_center_view("editor")
                    self.editor.clear(".py")
                    self.keycap_bar.reset()
                    self.key_timestamps.clear()
                    text_updated = True
                elif event_type == "SET_TASKS":
                    self.tasks = [
                        {"id": tid, "label": lbl, "status": "pending"}
                        for tid, lbl in cast("list[tuple[str, str]]", payload)
                    ]
                    self.sidebar.render_tasks(self.tasks)
                elif event_type == "TASK_STATUS":
                    tid, new_status, new_label = cast("tuple[str, str, str | None]", payload)
                    for t in self.tasks:
                        if t["id"] == tid:
                            t["status"] = new_status
                            if new_label:
                                t["label"] = new_label
                            break
                    self.sidebar.render_tasks(self.tasks)
                elif event_type == "ADD_FILE":
                    fname = cast("str", payload)
                    if fname not in self.project_files:
                        self.project_files.append(fname)
                        self._rebuild_explorer_and_tabs(self.project_files[0])
                elif event_type == "SWITCH_FILE":
                    fname = cast("str", payload)
                    ext = ".md" if fname.endswith(".md") else ".py"
                    self._rebuild_explorer_and_tabs(fname)
                    self._switch_center_view("editor")
                    self.editor.clear(ext)
                    self.keycap_bar.reset()
                    self.key_timestamps.clear()
                    text_updated = True
                elif event_type == "CHAR":
                    ch, key_for_osd = cast("tuple[str, str]", payload)
                    self.editor.append_text(ch)
                    self.key_timestamps.append(time.time())
                    text_updated = True
                    if key_for_osd:
                        self.keycap_bar.record_key(key_for_osd)
                        key_updated = True
                elif event_type == "BACKSPACE":
                    count = cast("int", payload)
                    if self.editor.backspace(count) > 0:
                        self.key_timestamps.append(time.time())
                        text_updated = True
                        self.keycap_bar.record_key("\b")
                        key_updated = True
                elif event_type == "TERM_CLEAR":
                    self.terminal.clear()
                elif event_type == "TERM_LINE":
                    text, tag = cast("tuple[str, str]", payload)
                    self.terminal.append(text, tag)
                elif event_type == "TERM_CHAR":
                    ch, tag, show_key = cast("tuple[str, str, bool]", payload)
                    self.terminal.append(ch, tag)
                    if show_key and ch:
                        self.key_timestamps.append(time.time())
                        self.keycap_bar.record_key(ch)
                        key_updated = True
                elif event_type == "CHAT_CLEAR_PAIR":
                    self.messenger.clear_pair()
                elif event_type == "CHAT_TYPING":
                    typing_text = cast("str", payload)
                    self.messenger.set_typing(typing_text)
                elif event_type == "CHAT_MSG":
                    channel, role_key, sender_name, message, auto_focus = cast(
                        "tuple[str, str, str, str, bool]", payload
                    )
                    self.messenger.add_bubble(
                        channel,
                        role_key,
                        sender_name,
                        message,
                        auto_focus,
                    )
                elif event_type == "BROWSER_SEARCHING":
                    query, url = cast("tuple[str, str]", payload)
                    self._switch_center_view("browser")
                    self.browser.show_searching(query, url)
                elif event_type == "BROWSER_RESULTS":
                    query, results, preview_text = cast(
                        "tuple[str, list[BrowserLookupResult], str | None]", payload
                    )
                    self._switch_center_view("browser")
                    self.browser.show_results(query, results, preview_text or "")
                elif event_type == "BROWSER_CLEAR":
                    self.browser.clear()
                elif event_type == "RELOAD":
                    reload_requested = True
            except queue.Empty:
                break

        if reload_requested:
            if self._reload_after_id is None:

                def _run_reload() -> None:
                    self._reload_after_id = None
                    if self._disposed:
                        return
                    from dova.runtime import reload_app  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable

                    if not reload_app() and not self._disposed:
                        with contextlib.suppress(tk.TclError):
                            self._poll_timer = self.root.after(15, self._poll_ui_queue)

                self._reload_after_id = self.root.after_idle(_run_reload)
            return

        if text_updated:
            self.editor.refresh_view()

        if key_updated:
            self.keycap_bar.render_history()

        self._poll_timer = self.root.after(15, self._poll_ui_queue)
