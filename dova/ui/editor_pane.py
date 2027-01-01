"""Code editor pane with line numbers and incremental syntax highlighting."""

import re
import tkinter as tk

ALL_SYNTAX_TAGS = (
    "keyword",
    "builtin",
    "string",
    "comment",
    "number",
    "func_def",
    "md_h1",
    "md_h2",
    "md_code",
    "md_bullet",
)

MARKDOWN_PATTERNS = [
    ("md_h1", r"^#\s+.*"),
    ("md_h2", r"^#{2,3}\s+.*"),
    ("md_code", r"`[^`]+`"),
    ("md_bullet", r"^\s*[-*]\s+"),
]

PYTHON_PATTERNS = [
    ("comment", r"#.*"),
    ("string", r"(\"\"\".*?\"\"\"|\'\'\'.*?\'\'\'|\".*?\"|\'.*?\')"),
    (
        "keyword",
        r"\b(def|class|return|if|elif|else|for|while|in|not|and|or|import|from|as|try|except|finally|with|yield|lambda|pass|break|continue|True|False|None|async|await|raise)\b",
    ),
    (
        "builtin",
        r"\b(print|len|range|int|str|float|list|dict|set|tuple|enumerate|zip|map|filter|sum|min|max|abs|open|isinstance|dataclass|Enum)\b",
    ),
    ("func_def", r"(?<=\bdef\s)\w+|(?<=\bclass\s)\w+"),
    ("number", r"\b\d+(\.\d+)?\b"),
]


class EditorPane:
    """Read-only code editor widget paired with a line-number gutter."""

    def __init__(self, parent: tk.Misc) -> None:
        """Initialize the editor pane."""
        self.current_ext = ".py"

        self.frame = tk.Frame(parent, bg="#1e1e24")
        self.frame.pack(fill="both", expand=True)

        self.line_numbers = tk.Text(
            self.frame,
            width=4,
            padx=8,
            pady=14,
            takefocus=0,
            border=0,
            bg="#1e1e24",
            fg="#52525b",
            font=("Consolas", 12),
            state="disabled",
            cursor="arrow",
        )
        self.line_numbers.pack(side="left", fill="y")

        tk.Frame(self.frame, width=1, bg="#27272a").pack(side="left", fill="y")

        self.code_area = tk.Text(
            self.frame,
            padx=16,
            pady=14,
            border=0,
            wrap="word",
            bg="#1e1e24",
            fg="#f4f4f5",
            insertbackground="#50FA7B",
            insertwidth=3,
            font=("Consolas", 12),
            spacing1=2,
            spacing3=2,
        )
        self.code_area.pack(side="left", fill="both", expand=True)
        self.code_area.bind("<Key>", lambda _e: "break")

        self._setup_syntax_tags()
        self.update_line_numbers()

    def _setup_syntax_tags(self) -> None:
        self.code_area.tag_configure(
            "keyword",
            foreground="#FF79C6",
            font=("Consolas", 12, "bold"),
        )
        self.code_area.tag_configure("builtin", foreground="#8BE9FD")
        self.code_area.tag_configure("string", foreground="#F1FA8C")
        self.code_area.tag_configure(
            "comment",
            foreground="#6272A4",
            font=("Consolas", 12, "italic"),
        )
        self.code_area.tag_configure("number", foreground="#BD93F9")
        self.code_area.tag_configure(
            "func_def",
            foreground="#50FA7B",
            font=("Consolas", 12, "bold"),
        )
        self.code_area.tag_configure(
            "md_h1",
            foreground="#FF79C6",
            font=("Consolas", 14, "bold"),
        )
        self.code_area.tag_configure(
            "md_h2",
            foreground="#8BE9FD",
            font=("Consolas", 13, "bold"),
        )
        self.code_area.tag_configure("md_code", foreground="#50FA7B")
        self.code_area.tag_configure(
            "md_bullet",
            foreground="#FFB86C",
            font=("Consolas", 12, "bold"),
        )

    def focus(self) -> None:
        """Focus."""
        self.code_area.focus_set()

    def clear(self, ext: str = ".py") -> None:
        """Clear."""
        self.current_ext = ext
        self.code_area.delete("1.0", "end")

    def append_text(self, ch: str) -> None:
        """Append text."""
        self.code_area.insert("end", ch)

    def backspace(self, count: int) -> int:
        """Backspace."""
        current_len = len(self.code_area.get("1.0", "end-1c"))
        to_delete = min(count, current_len)
        if to_delete > 0:
            self.code_area.delete(f"end-{to_delete + 1}c", "end-1c")
        return to_delete

    def refresh_view(self) -> None:
        """Refresh view."""
        self.code_area.see("end")
        self.code_area.mark_set("insert", "end")
        self.code_area.focus_set()
        self.apply_syntax_highlighting()
        self.update_line_numbers()

    def apply_syntax_highlighting(self) -> None:
        """Apply syntax highlighting."""
        content = self.code_area.get("end-4l", "end-1c")
        start_index = self.code_area.index("end-4l")

        for tag in ALL_SYNTAX_TAGS:
            self.code_area.tag_remove(tag, start_index, "end")

        patterns = MARKDOWN_PATTERNS if self.current_ext == ".md" else PYTHON_PATTERNS
        for tag, pattern in patterns:
            for match in re.finditer(pattern, content, flags=re.MULTILINE):
                s = f"{start_index}+{match.start()}c"
                e = f"{start_index}+{match.end()}c"
                self.code_area.tag_add(tag, s, e)

    def update_line_numbers(self) -> None:
        """Update line numbers."""
        lines = int(self.code_area.index("end-1c").split(".")[0])
        nums = "\n".join(str(i) for i in range(1, lines + 1))
        self.line_numbers.config(state="normal")
        self.line_numbers.delete("1.0", "end")
        self.line_numbers.insert("1.0", nums)
        self.line_numbers.config(state="disabled")
        self.line_numbers.yview_moveto(1.0)
