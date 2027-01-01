"""In-IDE browser lookup pane displaying @Coder's live web searches and loaded knowledge."""

import tkinter as tk

from dova.client.ui.tk_utils import yview_command
from dova.integrations.browser_lookup import BrowserLookupResult, launch_firefox_url


class BrowserPane:
    """Dark-themed read-only browser view showing URL bar, search results, and loaded text."""

    def __init__(self, parent: tk.Misc) -> None:
        """Initialize the browser pane."""
        self.frame = tk.Frame(parent, bg="#1e1e24")

        # Top navigation / address bar
        nav = tk.Frame(self.frame, bg="#16161b", pady=6, padx=10)
        nav.pack(fill="x")

        self.status_lbl = tk.Label(
            nav,
            text="IDLE",
            font=("Consolas", 8, "bold"),
            bg="#27272a",
            fg="#a1a1aa",
            padx=8,
            pady=2,
        )
        self.status_lbl.pack(side="left", padx=(0, 8))

        self.url_var = tk.StringVar(value="about:blank")
        self.url_entry = tk.Entry(
            nav,
            textvariable=self.url_var,
            state="readonly",
            readonlybackground="#121215",
            fg="#8BE9FD",
            font=("Consolas", 9),
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground="#27272a",
        )
        self.url_entry.pack(side="left", fill="x", expand=True, ipady=3)

        self.open_btn = tk.Button(
            nav,
            text="Open ↗",
            font=("Segoe UI", 8, "bold"),
            bg="#27272a",
            fg="#e4e4e7",
            activebackground="#3f3f46",
            activeforeground="#50FA7B",
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=8,
            pady=2,
            command=self._open_current_url,
        )
        self.open_btn.pack(side="left", padx=(8, 0))

        tk.Frame(self.frame, height=1, bg="#27272a").pack(fill="x")

        # Scrollable content area for results + fetched page text
        body = tk.Frame(self.frame, bg="#1e1e24")
        body.pack(fill="both", expand=True)

        self.content = tk.Text(
            body,
            padx=16,
            pady=12,
            border=0,
            wrap="word",
            bg="#1e1e24",
            fg="#e4e4e7",
            font=("Consolas", 10),
            spacing1=2,
            spacing3=2,
            cursor="arrow",
        )
        sb = tk.Scrollbar(body, orient="vertical", command=yview_command(self.content))
        self.content.configure(yscrollcommand=sb.set)
        self.content.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.content.bind("<Key>", lambda _e: "break")

        self.content.tag_configure(
            "heading",
            foreground="#8BE9FD",
            font=("Segoe UI", 11, "bold"),
        )
        self.content.tag_configure(
            "query",
            foreground="#F1FA8C",
            font=("Consolas", 10, "bold"),
        )
        self.content.tag_configure(
            "title",
            foreground="#50FA7B",
            font=("Segoe UI", 10, "bold"),
        )
        self.content.tag_configure(
            "url",
            foreground="#6272A4",
            font=("Consolas", 9, "underline"),
        )
        self.content.tag_configure(
            "snippet",
            foreground="#d4d4d8",
            font=("Segoe UI", 9),
        )
        self.content.tag_configure(
            "muted",
            foreground="#71717a",
            font=("Segoe UI", 9, "italic"),
        )
        self.content.tag_configure(
            "preview",
            foreground="#f4f4f5",
            font=("Consolas", 10),
        )

        self._show_placeholder()

    def _open_current_url(self) -> None:
        url = self.url_var.get().strip()
        if url.startswith(("http://", "https://")):
            launch_firefox_url(url)

    def _set_text(self, chunks: list[tuple[str, str]]) -> None:
        self.content.configure(state="normal")
        self.content.delete("1.0", "end")
        for text, tag in chunks:
            self.content.insert("end", text, tag)
        self.content.see("1.0")
        self.content.configure(state="disabled")

    def _show_placeholder(self) -> None:
        self._set_text(
            [
                ("Browser Lookup Ready\n", "heading"),
                (
                    (
                        "When @Coder starts a sprint, web lookup results and loaded "
                        "reference knowledge appear here automatically.\n"
                    ),
                    "muted",
                ),
            ],
        )

    def clear(self) -> None:
        """Clear."""
        self.set_state("IDLE", "about:blank", "#a1a1aa")
        self._show_placeholder()

    def set_state(self, status: str, url: str, color: str = "#8BE9FD") -> None:
        """Set state."""
        self.status_lbl.config(text=status.upper(), fg=color)
        if url:
            self.url_var.set(url)

    def show_searching(self, query: str, url: str) -> None:
        """Show searching."""
        self.set_state("SEARCHING", url, "#F1FA8C")
        self._set_text(
            [
                ("Searching the web...\n", "heading"),
                (f"Query: {query}\n\n", "query"),
                (
                    "Fetching results and loading reference knowledge for @Coder...\n",
                    "muted",
                ),
            ],
        )

    def show_results(
        self,
        query: str,
        results: list[BrowserLookupResult],
        preview_text: str = "",
    ) -> None:
        """Show results."""
        if not results:
            self.set_state("OFFLINE", self.url_var.get(), "#FF5555")
            self._set_text(
                [
                    ("No Browser Results\n", "heading"),
                    (f"Query: {query}\n\n", "query"),
                    (
                        (
                            "Web lookup returned no results (offline or blocked). "
                            "Continuing with available knowledge.\n"
                        ),
                        "muted",
                    ),
                ],
            )
            return

        self.set_state("LOADED", results[0].url, "#50FA7B")
        chunks: list[tuple[str, str]] = [
            ("Loaded Browser Knowledge\n", "heading"),
            (f"Query: {query}\n\n", "query"),
        ]
        for idx, item in enumerate(results, start=1):
            chunks.append((f"{idx}. {item.title}\n", "title"))
            chunks.append((f"   {item.url}\n", "url"))
            if item.snippet:
                chunks.append((f"   {item.snippet}\n", "snippet"))
            chunks.append(("\n", "snippet"))

        if preview_text:
            chunks.append(("Page Knowledge Preview\n", "heading"))
            chunks.append((preview_text + "\n", "preview"))

        self._set_text(chunks)
