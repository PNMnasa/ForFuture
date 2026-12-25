"""OBS-style 'Connect Account' dialog for # Manager OAuth account linking."""
from __future__ import annotations

import threading
import tkinter as tk

from source.integrations.account_manager import (
    PLATFORM_SPECS,
    SUPPORTED_PLATFORMS,
    AccountManager,
)


class AccountsDialog:
    """Modal Tkinter dialog for user-driven browser sign-in across platforms."""

    def __init__(self, root: tk.Tk, manager: AccountManager | None = None) -> None:
        self.root = root
        self.manager = manager if manager is not None else AccountManager()
        self.rows: dict[str, tuple[tk.Label, tk.Button, tk.Button]] = {}

        self.win = tk.Toplevel(root)
        self.win.title("Manager — Connect Accounts")
        self.win.geometry("500x360")
        self.win.configure(bg="#18181b")
        self.win.transient(root)
        self.win.grab_set()

        tk.Label(
            self.win,
            text="Connect Platform Accounts (OAuth)",
            font=("Segoe UI", 12, "bold"),
            bg="#18181b",
            fg="#f4f4f5",
        ).pack(anchor="w", padx=18, pady=(16, 4))

        tk.Label(
            self.win,
            text=(
                "Sign in once through each platform's own browser popup. "
                "Tokens are stored locally and never logged. "
                "GitHub here is strictly separate from # AI's simulated gh-cli."
            ),
            font=("Segoe UI", 8),
            bg="#18181b",
            fg="#a1a1aa",
            wraplength=460,
            justify="left",
        ).pack(anchor="w", padx=18, pady=(0, 12))

        for platform in SUPPORTED_PLATFORMS:
            spec = PLATFORM_SPECS[platform]
            row = tk.Frame(self.win, bg="#222229", pady=8, padx=12)
            row.pack(fill="x", padx=18, pady=4)

            tk.Label(
                row,
                text=spec.display_name,
                font=("Segoe UI", 10, "bold"),
                bg="#222229",
                fg="#e4e4e7",
                width=13,
                anchor="w",
            ).pack(side="left")

            status_lbl = tk.Label(
                row,
                text="Disconnected",
                font=("Consolas", 8),
                bg="#222229",
                fg="#71717a",
                anchor="w",
            )
            status_lbl.pack(side="left", fill="x", expand=True)

            disconnect_btn = tk.Button(
                row,
                text="Disconnect",
                font=("Segoe UI", 8),
                bg="#27272a",
                fg="#FF5555",
                relief="flat",
                bd=0,
                cursor="hand2",
                padx=8,
                pady=3,
                command=lambda p=platform: self._disconnect(p),  # type: ignore[misc]
            )
            disconnect_btn.pack(side="right", padx=(6, 0))

            connect_btn = tk.Button(
                row,
                text="Connect Account",
                font=("Segoe UI", 8, "bold"),
                bg="#2e4a3c",
                fg="#50FA7B",
                relief="flat",
                bd=0,
                cursor="hand2",
                padx=10,
                pady=3,
                command=lambda p=platform: self._connect_async(p),  # type: ignore[misc]
            )
            connect_btn.pack(side="right")

            self.rows[platform] = (status_lbl, connect_btn, disconnect_btn)

        self.feedback_var = tk.StringVar(value=f"Session store: {self.manager.store.backend_name}")
        tk.Label(
            self.win,
            textvariable=self.feedback_var,
            font=("Consolas", 8),
            bg="#18181b",
            fg="#8BE9FD",
            wraplength=460,
            justify="left",
        ).pack(anchor="w", padx=18, pady=(10, 0))

        self._refresh_all()

    def _refresh_all(self) -> None:
        for platform in SUPPORTED_PLATFORMS:
            status_lbl, connect_btn, disconnect_btn = self.rows[platform]
            if self.manager.status(platform) == "connected":
                label = self.manager.account_label(platform) or "Connected"
                status_lbl.config(text=f"● {label}", fg="#50FA7B")
                connect_btn.config(state="normal", text="Reconnect")
                disconnect_btn.config(state="normal")
            else:
                status_lbl.config(text="○ Disconnected", fg="#71717a")
                connect_btn.config(state="normal", text="Connect Account")
                disconnect_btn.config(state="disabled")

    def _disconnect(self, platform: str) -> None:
        self.manager.disconnect(platform)
        self.feedback_var.set(f"Disconnected {PLATFORM_SPECS[platform].display_name}.")
        self._refresh_all()

    def _connect_async(self, platform: str) -> None:
        display = PLATFORM_SPECS[platform].display_name
        status_lbl, connect_btn, _ = self.rows[platform]
        status_lbl.config(text="Waiting for browser...", fg="#F1FA8C")
        connect_btn.config(state="disabled")
        self.feedback_var.set(f"Opening {display} sign-in in your browser...")

        def worker() -> None:
            try:
                self.manager.connect(platform)
                msg = f"Connected {display}."
            except Exception as e:  # noqa: BLE001 - display OAuth errors safely in dialog
                msg = f"{display} sign-in failed: {e}"
            self.root.after(0, lambda m=msg: self._on_connect_done(m))  # type: ignore[misc]

        threading.Thread(target=worker, daemon=True, name=f"oauth-{platform}").start()

    def _on_connect_done(self, message: str) -> None:
        self.feedback_var.set(message)
        self._refresh_all()
