"""Simulated bash/git terminal pane component."""

import tkinter as tk


class TerminalPane:
    """Bottom center terminal output panel with colored git/diff tags."""

    def __init__(self, parent: tk.Misc) -> None:
        """Initialize the terminal pane."""
        tk.Frame(parent, height=1, bg="#27272a").pack(fill="x")
        self.frame = tk.Frame(parent, bg="#131316", height=150)
        self.frame.pack(fill="x")
        self.frame.pack_propagate(False)  # noqa: FBT003 - boolean positional argument kept for call-site compatibility

        term_header = tk.Frame(self.frame, bg="#131316")
        term_header.pack(fill="x", padx=12, pady=(6, 2))
        self.term_header_lbl = tk.Label(
            term_header,
            text="TERMINAL   bash · git:(main)",
            font=("Segoe UI", 8, "bold"),
            fg="#a1a1aa",
            bg="#131316",
        )
        self.term_header_lbl.pack(side="left")

        self.terminal_area = tk.Text(
            self.frame,
            padx=14,
            pady=4,
            border=0,
            wrap="word",
            bg="#131316",
            fg="#d4d4d8",
            font=("Consolas", 10),
            insertbackground="#50FA7B",
            insertwidth=2,
        )
        self.terminal_area.pack(fill="both", expand=True)
        self.terminal_area.bind("<Key>", lambda _e: "break")
        self.terminal_area.tag_configure(
            "prompt",
            foreground="#50FA7B",
            font=("Consolas", 10, "bold"),
        )
        self.terminal_area.tag_configure("cmd", foreground="#8BE9FD")
        self.terminal_area.tag_configure("out", foreground="#71717a")
        self.terminal_area.tag_configure(
            "git_hash",
            foreground="#FFB86C",
            font=("Consolas", 10, "bold"),
        )
        self.terminal_area.tag_configure("git_msg", foreground="#e4e4e7")
        self.terminal_area.tag_configure("diff_add", foreground="#50FA7B")
        self.terminal_area.tag_configure("diff_del", foreground="#FF5555")
        self.terminal_area.tag_configure(
            "graph",
            foreground="#FF79C6",
            font=("Consolas", 10, "bold"),
        )

    def set_branch(self, branch: str, color: str) -> None:
        """Set branch."""
        self.term_header_lbl.config(text=f"TERMINAL   bash · git:({branch})", fg=color)

    def clear(self) -> None:
        """Clear."""
        self.terminal_area.delete("1.0", "end")

    def append(self, text: str, tag: str = "out") -> None:
        """Append."""
        self.terminal_area.insert("end", text, tag)
        self.terminal_area.see("end")
