"""Mô phỏng hiệu ứng gõ lệnh trên terminal và các thao tác Git giả lập."""

import time
lazy import threading

lazy from dova.client.ui.studio_ui import AICodingASMRStudio
lazy from dova.environment.fake_env import FakeGitRepo
lazy from dova.shared.virtual_clock import VirtualClock

from .delay import calc_typing_delay
lazy from .ai_typing_sound import AITypingSound


def type_terminal_command(
    studio: AICodingASMRStudio,
    proj_name: str,
    cmd: str,
    sfx: AITypingSound,
    stop_event: threading.Event,
) -> None:
    """Gõ từng ký tự câu lệnh lên terminal kèm âm thanh phím bấm."""
    studio.push_term_line(f"dev@asmr:~/projects/{proj_name}$ ", "prompt")
    prev_char = ""
    for ch in cmd + "\n":
        if stop_event.is_set():
            return
        sfx.play_char(ch)
        studio.push_term_char(ch, tag="cmd", show_key=True)
        time.sleep(calc_typing_delay(prev_char, ch))
        prev_char = ch


def run_fake_terminal_scaffold(  # noqa: PLR0913, PLR0917 - parameter list kept to avoid a risky refactor; positional parameter list kept to avoid a risky refactor
    studio: AICodingASMRStudio,
    proj_name: str,
    filepaths: list[str],
    git_repo: FakeGitRepo,
    fake_clock: VirtualClock,
    sfx: AITypingSound,
    stop_event: threading.Event,
) -> None:
    """Khởi tạo cây thư mục dự án, git init và tạo root commit ban đầu."""
    studio.push_term_clear()
    dirs = sorted({"/".join(fp.split("/")[:-1]) for fp in filepaths if "/" in fp})
    mkdir_part = f"mkdir -p {' '.join(dirs)} && " if dirs else ""

    type_terminal_command(
        studio,
        proj_name,
        f"mkdir -p {proj_name} && cd {proj_name} && {mkdir_part}touch {' '.join(filepaths)}",
        sfx,
        stop_event,
    )
    for fp in filepaths:
        if stop_event.is_set():
            return
        studio.push_add_file_to_tree(fp)
        time.sleep(0.08)

    type_terminal_command(studio, proj_name, "git init -b main", sfx, stop_event)
    studio.push_term_line(
        f"Initialized empty Git repository in /home/dev/projects/{proj_name}/.git/\n",
        "out",
    )
    studio.push_branch_update(proj_name, "main")

    type_terminal_command(
        studio,
        proj_name,
        'git add . && git commit -m "chore: initial project scaffold"',
        sfx,
        stop_event,
    )
    c0 = git_repo.commit(
        "project-root",
        "chore: initial project scaffold",
        fake_clock.now_hhmm(),
    )
    studio.push_term_line(f"[main (root-commit) {c0['hash']}] {c0['message']}\n", "out")
    studio.push_term_line(f" {len(filepaths)} files changed, 0 insertions(+)\n", "out")


def show_fake_git_diff_in_terminal(  # noqa: PLR0913, PLR0917 - parameter list kept to avoid a risky refactor; positional parameter list kept to avoid a risky refactor
    studio: AICodingASMRStudio,
    proj_name: str,
    filepath: str,
    old_count: int,
    new_count: int,
    sfx: AITypingSound,
    stop_event: threading.Event,
) -> None:
    """Hiển thị thống kê git diff --stat sau khi @Coder sửa code theo review."""
    type_terminal_command(
        studio,
        proj_name,
        f"git diff --stat {filepath}",
        sfx,
        stop_event,
    )
    added = max(3, new_count - old_count + 4)
    removed = 2
    studio.push_term_line(f" {filepath} | {added + removed} ", "git_msg")
    studio.push_term_line("+" * min(added, 12), "diff_add")
    studio.push_term_line("-" * removed + "\n", "diff_del")
    studio.push_term_line(
        f" 1 file changed, {added} insertions(+), {removed} deletions(-)\n",
        "out",
    )


def show_fake_git_history_in_terminal(
    studio: AICodingASMRStudio,
    proj_name: str,
    git_repo: FakeGitRepo,
    sfx: AITypingSound,
    stop_event: threading.Event,
) -> None:
    """In lịch sử commit dạng cây git log --graph --oneline."""
    type_terminal_command(
        studio,
        proj_name,
        "git log --graph --oneline -n 5",
        sfx,
        stop_event,
    )
    for c in git_repo.recent_logs(5):
        prefix = "| * " if (not c["is_merge"] and c["branch"] != "main") else "*   "
        studio.push_term_line(prefix, "graph")
        studio.push_term_line(f"{c['hash']} ", "git_hash")
        studio.push_term_line(f"({c['time']}) {c['message']}\n", "git_msg")
        time.sleep(0.08)
