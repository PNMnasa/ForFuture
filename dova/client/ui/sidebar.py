"""Left sidebar component containing the file explorer and agent tasks list."""

import tkinter as tk

from dova.client.ui.theme import file_icon


class SidebarPanel:
    """Explorer file tree + Agent Tasks checklist."""

    def __init__(self, parent: tk.Misc) -> None:
        """Initialize the sidebar panel."""
        self.frame = tk.Frame(parent, bg="#16161a", width=245)
        self.frame.pack(side="left", fill="y")
        self.frame.pack_propagate(False)  # noqa: FBT003 - boolean positional argument kept for call-site compatibility

        tk.Label(
            self.frame,
            text="EXPLORER",
            font=("Segoe UI", 8, "bold"),
            bg="#16161a",
            fg="#71717a",
            anchor="w",
            padx=14,
        ).pack(fill="x", pady=(10, 4))

        self.project_title_lbl = tk.Label(
            self.frame,
            text="▾ WORKSPACE (main)",
            font=("Consolas", 10, "bold"),
            bg="#16161a",
            fg="#e4e4e7",
            anchor="w",
            padx=12,
            pady=3,
        )
        self.project_title_lbl.pack(fill="x")

        self.files_list_frame = tk.Frame(self.frame, bg="#16161a")
        self.files_list_frame.pack(fill="x", pady=(2, 8))

        tk.Frame(self.frame, height=1, bg="#27272a").pack(fill="x", pady=4)

        task_header_frame = tk.Frame(self.frame, bg="#16161a")
        task_header_frame.pack(fill="x", padx=14, pady=(6, 4))

        tk.Label(
            task_header_frame,
            text="AGENT TASKS",
            font=("Segoe UI", 8, "bold"),
            bg="#16161a",
            fg="#71717a",
        ).pack(side="left")

        self.task_counter_lbl = tk.Label(
            task_header_frame,
            text="0/0",
            font=("Consolas", 8, "bold"),
            bg="#16161a",
            fg="#50FA7B",
        )
        self.task_counter_lbl.pack(side="right")

        self.tasks_list_frame = tk.Frame(self.frame, bg="#16161a")
        self.tasks_list_frame.pack(fill="both", expand=True, pady=2)

    def set_project_title(self, project_name: str, branch: str, color: str) -> None:
        """Set project title."""
        self.project_title_lbl.config(
            text=f"▾ {project_name.upper()} ({branch})",
            fg=color,
        )

    def rebuild_files(self, project_files: list[str], active_file: str) -> None:
        """Rebuild files."""
        for widget in self.files_list_frame.winfo_children():
            widget.destroy()

        rendered_dirs: set[str] = set()
        for filepath in sorted(project_files, key=lambda p: ("/" not in p, p)):
            parts = filepath.split("/")
            for depth in range(len(parts) - 1):
                dir_path = "/".join(parts[: depth + 1])
                if dir_path in rendered_dirs:
                    continue
                rendered_dirs.add(dir_path)
                indent = "  " * depth
                tk.Label(
                    self.files_list_frame,
                    text=f" {indent}▾ 📁 {parts[depth]}",
                    font=("Consolas", 10, "bold"),
                    bg="#16161a",
                    fg="#a1a1aa",
                    anchor="w",
                    padx=10,
                    pady=2,
                ).pack(fill="x")

            indent = "  " * (len(parts) - 1)
            base_name = parts[-1]
            is_active = filepath == active_file
            icon = file_icon(base_name)
            tk.Label(
                self.files_list_frame,
                text=f" {indent}  {icon} {base_name}",
                font=("Consolas", 10, "bold" if is_active else "normal"),
                bg="#27272f" if is_active else "#16161a",
                fg="#50FA7B" if is_active else "#d4d4d8",
                anchor="w",
                padx=10,
                pady=3,
            ).pack(fill="x")

    def render_tasks(self, tasks: list[dict[str, str]]) -> None:
        """Render tasks."""
        for widget in self.tasks_list_frame.winfo_children():
            widget.destroy()

        done_count = sum(1 for t in tasks if t["status"] == "done")
        self.task_counter_lbl.config(text=f"{done_count}/{len(tasks)}")

        for t in tasks:
            status = t["status"]
            font: tuple[str, int] | tuple[str, int, str]
            if status == "done":
                prefix, fg, bg, font = (
                    "☑",
                    "#6272A4",
                    "#16161a",
                    ("Segoe UI", 9, "overstrike"),
                )
            elif status == "review":
                prefix, fg, bg, font = (
                    "↺",
                    "#FF79C6",
                    "#251e29",
                    ("Segoe UI", 9, "bold"),
                )
            elif status == "active":
                prefix, fg, bg, font = (
                    "◉",
                    "#FFB86C",
                    "#232229",
                    ("Segoe UI", 9, "bold"),
                )
            else:
                prefix, fg, bg, font = "☐", "#a1a1aa", "#16161a", ("Segoe UI", 9)

            tk.Label(
                self.tasks_list_frame,
                text=f" {prefix}  {t['label']}",
                font=font,
                fg=fg,
                bg=bg,
                anchor="w",
                justify="left",
                wraplength=215,
                padx=12,
                pady=4,
            ).pack(fill="x")
