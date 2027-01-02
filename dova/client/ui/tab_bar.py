"""Top tab bar component with file tabs and status badges."""

import tkinter as tk

from dova.client.ui.theme import file_icon


class TopTabBar:
    """Top horizontal bar showing open file tabs and Role/WPM/Weather/Clock badges."""

    def __init__(self, parent: tk.Misc, clock_text: str, weather_text: str) -> None:
        """Initialize the top tab bar."""
        self.frame = tk.Frame(parent, bg="#121214", height=36)
        self.frame.pack(fill="x")
        self.frame.pack_propagate(False)  # noqa: FBT003 - boolean positional argument kept for call-site compatibility

        self.tabs_container = tk.Frame(self.frame, bg="#121214")
        self.tabs_container.pack(side="left", fill="y")

        self.clock_badge = tk.Label(
            self.frame,
            text=clock_text,
            font=("Consolas", 9),
            bg="#121214",
            fg="#a1a1aa",
            padx=12,
        )
        self.clock_badge.pack(side="right")

        tk.Frame(self.frame, width=1, bg="#27272a").pack(side="right", fill="y", pady=8)

        self.weather_badge = tk.Label(
            self.frame,
            text=weather_text,
            font=("Consolas", 9),
            bg="#121214",
            fg="#BD93F9",
            padx=12,
        )
        self.weather_badge.pack(side="right")

        tk.Frame(self.frame, width=1, bg="#27272a").pack(side="right", fill="y", pady=8)

        self.wpm_badge = tk.Label(
            self.frame,
            text="⚡ 0 WPM",
            font=("Consolas", 9, "bold"),
            bg="#121214",
            fg="#8BE9FD",
            padx=12,
        )
        self.wpm_badge.pack(side="right")

        tk.Frame(self.frame, width=1, bg="#27272a").pack(side="right", fill="y", pady=8)

        self.role_badge = tk.Label(
            self.frame,
            text="● @Coder: READY",
            font=("Consolas", 9, "bold"),
            bg="#121214",
            fg="#50FA7B",
            padx=12,
        )
        self.role_badge.pack(side="right")

    def rebuild_tabs(self, project_files: list[str], active_file: str) -> None:
        """Rebuild tabs."""
        for widget in self.tabs_container.winfo_children():
            widget.destroy()

        for filepath in project_files:
            base_name = filepath.split("/")[-1]
            is_active = filepath == active_file
            icon = file_icon(base_name)
            tab = tk.Label(
                self.tabs_container,
                text=f" {icon} {base_name} \u00d7 ",
                font=("Segoe UI", 9, "bold" if is_active else "normal"),
                bg="#1e1e24" if is_active else "#121214",
                fg="#f4f4f5" if is_active else "#71717a",
                padx=8,
                pady=8,
            )
            tab.pack(side="left")
            tk.Frame(self.tabs_container, width=1, bg="#27272a").pack(
                side="left",
                fill="y",
            )

    def set_role(self, text: str, color: str) -> None:
        """Set role."""
        self.role_badge.config(text=text, fg=color)

    def set_clock(self, text: str) -> None:
        """Set clock."""
        self.clock_badge.config(text=text)

    def set_weather(self, text: str) -> None:
        """Set weather."""
        self.weather_badge.config(text=text)

    def set_wpm(self, wpm: int) -> None:
        """Set wpm."""
        self.wpm_badge.config(text=f"⚡ {wpm} WPM")
