import logging
import random
import threading
import time
from typing import Any

from source.shared.virtual_clock import VirtualClock

from ..environment.fake_env import FakeGitRepo
from ..integrations.browser_lookup import (
    READ_ONLY_SITES,
    BrowserLookup,
    build_site_search_url,
    format_lookup_results,
)
from ..integrations.discord_bridge import DiscordBridge
from ..integrations.github_bridge import GitHubBridge
from ..integrations.mcp_context7 import fetch_context7_docs
from ..integrations.obs_bridge import OBSBridge
from ..integrations.vtuber_bridge import VTubeStudioBridge
from ..integrations.x_bridge import XBridge
from ..ui.studio_ui import AICodingASMRStudio
from . import llm_engine
from .ai_typing_sound import AITypingSound
from .delay import calc_typing_delay
from .fake_gh_cli import FakeGHCLI
from .llm_engine import (
    close_active_stream,  # noqa: F401 - re-exported for runtime compatibility
    init_models_auto,
)
from .lounge_worker import independent_lounge_chatter  # noqa: F401 - re-exported for runtime compatibility
from .memory import StudioMemory
from .sprint_agents import generate_project_blueprint, review_code_with_reviewer_role
from .terminal_simulator import (
    run_fake_terminal_scaffold,
    show_fake_git_diff_in_terminal,
    show_fake_git_history_in_terminal,
    type_terminal_command,
)

logger = logging.getLogger(__name__)

ADJACENT_KEYS = {
    "a": "s", "b": "n", "c": "v", "d": "f", "e": "r", "f": "g", "g": "h",
    "h": "j", "i": "o", "j": "k", "k": "l", "l": "k", "m": "n", "n": "m",
    "o": "p", "p": "o", "q": "w", "r": "t", "s": "d", "t": "y", "u": "i",
    "v": "b", "w": "e", "x": "c", "y": "u", "z": "x",
}

MICRO_BREAKS = [
    ("COFFEE_BREAK", "● @Coder: SIPPING COFFEE", "#F1FA8C", "*refills iced coffee before the next sprint* ☕", 2.2),
    ("STRETCH", "● @Coder: STRETCHING", "#BD93F9", "*stretches shoulders and checks the rain outside*", 2.0),
]


def _maybe_take_micro_break(
    studio: AICodingASMRStudio,
    fake_clock: VirtualClock,
    vtuber: VTubeStudioBridge,
    stop_event: threading.Event,
) -> None:
    """Occasionally pause between sprints for a realistic human micro-break."""
    if random.random() > 0.6:
        return
    hour, _ = fake_clock.current_time()
    if hour < 5 and random.random() < 0.4:
        state, badge, color, msg, duration = (
            "SLEEPY", "● @Coder: QUICK YAWN", "#BD93F9", "*late-night yawn — grabbing one more sip of coffee*", 2.4
        )
    else:
        state, badge, color, msg, duration = random.choice(MICRO_BREAKS)
    vtuber.trigger_state(state)
    studio.push_role_badge(badge, color)
    studio.push_chat_msg("lounge", "coder", "@Coder", msg, auto_focus=False)
    stop_event.wait(duration)


def write_file_stream(
    studio: AICodingASMRStudio,
    filepath: str,
    sys_prompt: str,
    full_prompt: str,
    is_markdown: bool,
    mid_file_ping: tuple[str, str] | None,
    sfx: AITypingSound,
    vtuber: VTubeStudioBridge,
    stop_event: threading.Event,
) -> list[str]:
    """Stream LLM output into the editor with typing sounds, think-tag stripping, and fence handling."""
    llm_engine.reset_abort_flag()

    written_lines: list[str] = []
    ping_done = (mid_file_ping is None)

    prev_char = ""
    raw_buffer = ""
    line_buffer = ""
    in_think_block = False
    in_code_block = False
    saw_fence = False
    line_counts: dict[str, int] = {}
    think_started_logged = False
    think_token_count = 0
    typos_made = 0

    def type_clean_line(content_line: str) -> None:
        nonlocal prev_char, ping_done, typos_made
        written_lines.append(content_line.rstrip("\n"))

        if not ping_done and len(written_lines) == 12 and mid_file_ping is not None:
            ping_done = True
            rev_q, coder_a = mid_file_ping
            vtuber.trigger_state("CHATTING")
            studio.push_role_badge("● @Coder: PAUSED TO CHAT", "#8BE9FD")
            studio.push_chat_typing("@Reviewer is typing...")
            if stop_event.wait(0.7):
                return
            studio.push_chat_msg("pair", "reviewer", "@Reviewer", rev_q, auto_focus=True)

            studio.push_chat_typing("@Coder paused coding to reply...")
            if stop_event.wait(1.3):
                return
            studio.push_chat_msg("pair", "coder", "@Coder", coder_a, auto_focus=True)
            studio.push_chat_typing("All caught up")
            studio.push_role_badge(f"● @Coder: WRITING {filepath.split('/')[-1]}", "#50FA7B")
            vtuber.trigger_state("WRITING")

        stripped = content_line.lstrip(" ")
        leading_spaces = len(content_line) - len(stripped)
        tabs = leading_spaces // 4
        rem_spaces = leading_spaces % 4

        for _ in range(tabs):
            if stop_event.is_set():
                return
            sfx.play_char("\t")
            studio.push_char("    ", "\t")
            time.sleep(calc_typing_delay(prev_char, "\t"))
            prev_char = "\t"

        for _ in range(rem_spaces):
            if stop_event.is_set():
                return
            sfx.play_char(" ")
            studio.push_char(" ", " ")
            time.sleep(calc_typing_delay(prev_char, " "))
            prev_char = " "

        if stripped.startswith(("def ", "class ")) and written_lines and random.random() < 0.35:
            vtuber.trigger_state("THINKING")
            if stop_event.wait(random.uniform(0.35, 0.7)):
                return
            vtuber.trigger_state("WRITING")

        for ch in stripped:
            if stop_event.is_set():
                return
            # Occasional realistic typo followed by a quick backspace fix.
            if (
                typos_made < 2
                and ch.isascii()
                and ch.lower() in ADJACENT_KEYS
                and random.random() < 0.02
            ):
                typos_made += 1
                wrong = ADJACENT_KEYS[ch.lower()]
                if ch.isupper():
                    wrong = wrong.upper()
                sfx.play_char(wrong)
                studio.push_char(wrong, wrong)
                time.sleep(random.uniform(0.14, 0.28))
                if stop_event.is_set():
                    return
                vtuber.trigger_state("FIXING_TYPO")
                sfx.play_char("\b")
                studio.push_backspace(1)
                time.sleep(random.uniform(0.06, 0.14))
                vtuber.trigger_state("WRITING")
            sfx.play_char(ch)
            studio.push_char(ch, ch)
            time.sleep(calc_typing_delay(prev_char, ch))
            prev_char = ch

    if llm_engine.code_llm is None:
        raise RuntimeError("code_llm chưa được khởi tạo")

    with llm_engine.code_llm_lock:
        stream = llm_engine.code_llm.create_chat_completion(
            messages=[
                {"role": "system", "content": sys_prompt + "\nStart directly with the output. /no_think"},
                {"role": "user", "content": full_prompt},
            ],
            max_tokens=2200 if is_markdown else 2800,
            temperature=0.5,
            repeat_penalty=1.2,
            stream=True,
        )

        for raw_chunk in stream:
            if stop_event.is_set() or llm_engine.abort_generation_flag:
                break

            chunk: Any = raw_chunk
            choice = chunk["choices"][0]
            delta = choice.get("delta", {})
            is_done = choice.get("finish_reason") is not None

            resp_piece = str(delta.get("content", ""))
            raw_buffer += resp_piece

            while True:
                if not in_think_block:
                    if "<think>" not in raw_buffer:
                        if is_done:
                            line_buffer += raw_buffer
                            raw_buffer = ""
                        elif len(raw_buffer) > 7:
                            line_buffer += raw_buffer[:-7]
                            raw_buffer = raw_buffer[-7:]
                        break

                    before, after = raw_buffer.split("<think>", 1)
                    line_buffer += before
                    raw_buffer = after
                    in_think_block = True
                    if not think_started_logged:
                        think_started_logged = True
                        vtuber.trigger_state("THINKING")
                        studio.push_role_badge(f"● @Coder: THINKING ({filepath.split('/')[-1]})", "#BD93F9")
                        studio.push_term_line("[think] ", "out")
                    continue

                think_token_count += 1
                if think_token_count % 25 == 0:
                    studio.push_term_line(".", "out")
                if "</think>" not in raw_buffer:
                    if len(raw_buffer) > 10:
                        raw_buffer = raw_buffer[-10:]
                    break

                _, after = raw_buffer.split("</think>", 1)
                raw_buffer = after
                in_think_block = False
                if think_started_logged:
                    think_started_logged = False
                    studio.push_term_line(f" done ({think_token_count} toks)\n", "out")
                    studio.push_role_badge(f"● @Coder: WRITING {filepath.split('/')[-1]}", "#50FA7B")
                    vtuber.trigger_state("WRITING")

            while "\n" in line_buffer:
                line, line_buffer = line_buffer.split("\n", 1)
                fence_check = line.strip()

                if fence_check.startswith("```"):
                    line_counts[fence_check] = line_counts.get(fence_check, 0) + 1
                    if line_counts[fence_check] > 3:
                        line_buffer = ""
                        saw_fence = True
                        in_code_block = False
                        break
                else:
                    line_counts.clear()

                if is_markdown:
                    if not fence_check.startswith("```"):
                        type_clean_line(line + "\n")
                    continue

                if fence_check.startswith("```"):
                    saw_fence = True
                    in_code_block = not in_code_block
                    if not in_code_block:
                        line_buffer = ""
                        break
                    continue

                if saw_fence:
                    if in_code_block:
                        type_clean_line(line + "\n")
                    continue

                is_code_start = (
                    line.startswith((" ", "\t", "def ", "class ", "import ", "from ", "@", "#", '"""', "'''"))
                    or ("=" in line and not line.endswith(":"))
                )
                if is_code_start or written_lines:
                    type_clean_line(line + "\n")

            if not is_markdown and saw_fence and not in_code_block:
                break

            if is_done:
                if think_started_logged:
                    studio.push_term_line(f" ended ({think_token_count} toks)\n", "out")
                tail = line_buffer.strip()
                if (
                    tail
                    and not tail.startswith("```")
                    and not tail.startswith("<think")
                    and (is_markdown or in_code_block or len(written_lines) > 0)
                ):
                    type_clean_line(line_buffer)
                break

    if not written_lines and not stop_event.is_set():
        fallback_line = "# TODO: Implementation pending review\n" if not is_markdown else f"# {filepath}\n"
        type_clean_line(fallback_line)

    return written_lines


# ==============================================================================
# LUỒNG ĐỘC LẬP 2: NHÓM 2 NGƯỜI (#pair-dev) - @CODER & @REVIEWER (CHẠY 24/7)
# ==============================================================================
def stream_ai_coding(
    studio: AICodingASMRStudio,
    fake_clock: VirtualClock,
    sfx: AITypingSound,
    vtuber: VTubeStudioBridge,
    stop_event: threading.Event,
    x_bridge: XBridge | None = None,
    github_bridge: GitHubBridge | None = None,
    discord_bridge: DiscordBridge | None = None,
    obs_bridge: OBSBridge | None = None,
    memory: StudioMemory | None = None,
    browser_lookup: BrowserLookup | None = None,
) -> None:
    """Run the continuous #pair-dev coding sprint loop with @Coder and @Reviewer."""
    # Nạp model từ đường dẫn cố định và khóa vào RAM/VRAM (tối ưu chống Disk I/O)
    init_models_auto(studio)
    git_repo = FakeGitRepo()
    fake_gh = FakeGHCLI()

    while not stop_event.is_set():
        try:
            git_repo.reset()
            vtuber.trigger_state("THINKING")
            if obs_bridge is not None:
                obs_bridge.trigger_state("THINKING")
            studio.push_role_badge("● @Coder: ARCHITECTING", "#8BE9FD")
            studio.push_new_project("planning...", [])
            studio.push_set_tasks([("plan", "Design project architecture")])
            studio.push_task_status("plan", "active")
            studio.push_chat_clear_pair()

            project = generate_project_blueprint()
            proj_name = project["project_name"]
            files = project["files"]
            filepaths = [f[0] for f in files]

            agent_tasks = [
                ("plan", "Design project architecture"),
                ("scaffold", "Git init & scaffold files"),
                ("mcp", "Fetch library docs via Context7"),
            ]
            for idx, (fpath, ttitle, _) in enumerate(files):
                agent_tasks.append((f"file_{idx}", f"{ttitle} ({fpath.split('/')[-1]})"))

            studio.push_set_tasks(agent_tasks)
            studio.push_task_status("plan", "done")

            # 1. Scaffold & git init -b main
            vtuber.trigger_state("WRITING")
            studio.push_role_badge("● @Coder: GIT INIT", "#50FA7B")
            studio.push_task_status("scaffold", "active")
            studio.push_new_project(proj_name, [])
            run_fake_terminal_scaffold(studio, proj_name, filepaths, git_repo, fake_clock, sfx, stop_event)
            if stop_event.is_set():
                return
            studio.push_task_status("scaffold", "done")

            root_commit = git_repo.recent_logs(1)[0]
            _, gh_repo_out = fake_gh.execute(
                f'gh repo create {proj_name} --description "{project["idea"]}" --public'
            )
            studio.push_term_line(f"[gh-sim] {gh_repo_out}", "out")
            _, gh_issue_out = fake_gh.execute(
                f'gh issue create --title "Implement {proj_name} modules" --body "{project["idea"]}"'
            )
            studio.push_term_line(f"[gh-sim] {gh_issue_out}", "out")
            studio.push_chat_msg(
                "pair", "coder", "@Coder",
                f"Initialized `{proj_name}` on `main` (`{root_commit['hash']}`). Ready for feature branches?",
                auto_focus=True,
            )
            if stop_event.wait(0.8):
                return
            studio.push_chat_msg("pair", "reviewer", "@Reviewer", "Ready! Cut a branch per module and ping me before merging.", auto_focus=True)

            # 2. Primary browser lookup (always displayed in GUI) + Context7 MCP supplement
            studio.push_task_status("mcp", "active")
            active_browser = browser_lookup if browser_lookup is not None else BrowserLookup()
            target_lib = "fastapi" if "api" in proj_name else ("aiosqlite" if "sqlite" in proj_name else "pydantic")
            browser_query = f"python {target_lib} {project['idea']}"
            search_url = build_site_search_url("stackoverflow", browser_query)

            browser_docs = ""
            if active_browser.is_enabled:
                vtuber.trigger_state("READING")
                studio.push_role_badge("● @Coder: BROWSING WEB", "#8BE9FD")
                studio.push_browser_searching(browser_query, search_url)
                studio.push_term_line(
                    f"[browser:lookup] searching '{browser_query}' across Stack Overflow, "
                    "Python docs, and GitHub...\n",
                    "out",
                )

                dev_results = active_browser.search_dev_sources(
                    browser_query,
                    max_results_per_site=2,
                    open_firefox=active_browser.open_in_browser,
                )
                results = [
                    item
                    for site in READ_ONLY_SITES
                    for item in dev_results.get(site, [])
                ]
                preview_text = ""
                if results:
                    preview_text = active_browser.fetch_page(results[0].url, max_chars=700)
                    browser_docs = format_lookup_results(results, max_chars=active_browser.max_chars)
                    if preview_text:
                        browser_docs = f"{browser_docs}\n\nExcerpt:\n{preview_text[:500]}"
                    studio.push_term_line(
                        f"[browser:lookup] loaded {len(results)} result(s) ({len(browser_docs)} chars).\n", "out"
                    )
                else:
                    studio.push_term_line("[browser:lookup] no results (offline or blocked).\n", "out")

                studio.push_browser_results(browser_query, results, preview_text)
                if stop_event.wait(0.8):
                    return
            else:
                studio.push_browser_clear()
                studio.push_term_line("[browser:lookup] disabled via BROWSER_LOOKUP_ENABLED=0.\n", "out")

            studio.push_term_line(f"[mcp:context7] supplementing with '{target_lib}' docs...\n", "out")
            mcp_docs = fetch_context7_docs(target_lib, project["idea"])
            if mcp_docs:
                studio.push_term_line(f"[mcp:context7] supplemental docs ready ({len(mcp_docs)} chars).\n", "out")
            else:
                studio.push_term_line("[mcp:context7] unavailable (offline or MCP error); using browser knowledge only.\n", "out")
            studio.push_task_status("mcp", "done")

            if stop_event.wait(0.5):
                return

            previous_files_summary: list[str] = []
            revisions_used = 0

            # 3. Quy trình nhánh Git cho từng file
            for idx, (filepath, ttitle, task_prompt) in enumerate(files):
                if stop_event.is_set():
                    return

                task_id = f"file_{idx}"
                base_name = filepath.split("/")[-1]
                is_markdown = filepath.endswith(".md")
                branch_slug = base_name.split(".")[0].replace("_", "-")
                feat_branch = f"docs/{branch_slug}" if is_markdown else f"feat/{branch_slug}"

                vtuber.trigger_state("WRITING")
                git_repo.checkout_branch(feat_branch)
                studio.push_branch_update(proj_name, feat_branch)
                type_terminal_command(studio, proj_name, f"git checkout -b {feat_branch}", sfx, stop_event)
                studio.push_term_line(f"Switched to a new branch '{feat_branch}'\n", "out")

                studio.push_role_badge(f"● @Coder: WRITING {base_name}", "#50FA7B")
                studio.push_task_status(task_id, "active")
                studio.push_switch_file(filepath)
                if stop_event.wait(0.4):
                    return

                context_note = ""
                if previous_files_summary:
                    context_note = "Project context so far:\n" + "\n".join(previous_files_summary) + "\n\n"
                if browser_docs:
                    context_note += f"Primary browser reference:\n{browser_docs[:700]}\n\n"
                if mcp_docs and not is_markdown:
                    context_note += f"Supplemental Context7 docs:\n{mcp_docs[:500]}\n\n"

                ping_pair = None
                if not is_markdown and git_repo.commits:
                    last_c = git_repo.recent_logs(1)[0]
                    ping_pair = (
                        f"Does `{base_name}` match the interfaces merged in `{last_c['hash']}`?",
                        f"Checked `{last_c['hash']}` — importing directly from it now.",
                    )

                if is_markdown:
                    sys_prompt = (
                        "You are a senior software architect writing clean documentation. "
                        "Output ONLY raw Markdown content. Do not wrap the entire output in ```markdown fences."
                    )
                    full_prompt = f"{context_note}Project structure: {', '.join(filepaths)}.\n{task_prompt}"
                else:
                    sys_prompt = (
                        "You are @Coder building a multi-file Python project. "
                        "Output ONLY valid Python code inside ```python and ``` blocks. "
                        "Keep code clean, concise, and stop immediately after closing ```."
                    )
                    full_prompt = (
                        f"{context_note}"
                        f"Write a clean implementation for `{filepath}` in project `{proj_name}`. "
                        f"Task: {task_prompt} Output code only."
                    )

                written_lines = write_file_stream(
                    studio, filepath, sys_prompt, full_prompt, is_markdown, ping_pair, sfx, vtuber, stop_event
                )
                if stop_event.is_set():
                    return

                # --- @REVIEWER AUDIT & XEM GIT LOG --GRAPH ---
                if not is_markdown and written_lines:
                    vtuber.trigger_state("CHATTING")
                    studio.push_role_badge("● @Coder: PAUSED FOR REVIEW", "#8BE9FD")
                    studio.push_chat_msg("pair", "coder", "@Coder", f"Drafted `{base_name}` on `{feat_branch}`. Ready for review?", auto_focus=True)
                    if stop_event.wait(0.6):
                        return

                    vtuber.trigger_state("READING")
                    studio.push_role_badge(f"● @Reviewer: AUDITING {base_name}", "#FFB86C")
                    studio.push_chat_typing("@Reviewer is inspecting git log & code...")
                    studio.push_task_status(task_id, "review", f"@Reviewer auditing {base_name}...")

                    show_fake_git_history_in_terminal(studio, proj_name, git_repo, sfx, stop_event)

                    allow_rev = (revisions_used < 1 and idx >= 2)
                    review = review_code_with_reviewer_role(filepath, "\n".join(written_lines), git_repo, allow_rev)

                    if not review["approved"]:
                        revisions_used += 1
                        vtuber.trigger_state("REVIEW_FAIL")
                        studio.push_chat_msg("pair", "reviewer", "@Reviewer", review["feedback"], auto_focus=True)
                        studio.push_chat_typing("@Coder is reading feedback...")
                        if stop_event.wait(1.3):
                            return

                        studio.push_chat_msg("pair", "coder", "@Coder", review["coder_reply"], auto_focus=True)
                        studio.push_chat_typing("All caught up")
                        if stop_event.wait(0.4):
                            return

                        old_line_count = len(written_lines)
                        vtuber.trigger_state("REVISING")
                        studio.push_role_badge(f"● @Coder: REVISING {base_name}", "#FF79C6")
                        studio.push_task_status(task_id, "active", f"@Coder revising {base_name}...")
                        studio.push_switch_file(filepath)
                        if stop_event.wait(0.4):
                            return

                        revise_prompt = (
                            f"Your previous draft of `{filepath}`:\n```python\n" + "\n".join(written_lines) + "\n```\n\n"
                            f"@Reviewer feedback: \"{review['feedback']}\"\n"
                            f"Rewrite `{filepath}` addressing @Reviewer's feedback. Output code only."
                        )
                        written_lines = write_file_stream(
                            studio, filepath, sys_prompt, revise_prompt, False, None, sfx, vtuber, stop_event
                        )
                        if stop_event.is_set():
                            return

                        show_fake_git_diff_in_terminal(studio, proj_name, filepath, old_line_count, len(written_lines), sfx, stop_event)

                        vtuber.trigger_state("READING")
                        studio.push_role_badge(f"● @Reviewer: VERIFYING {base_name}", "#FFB86C")
                        studio.push_chat_typing("@Reviewer is verifying diff...")
                        if stop_event.wait(0.7):
                            return
                        studio.push_chat_msg("pair", "reviewer", "@Reviewer", f"Diff looks clean! Approved to merge `{feat_branch}` ✓", auto_focus=True)
                    else:
                        studio.push_chat_msg("pair", "reviewer", "@Reviewer", f"LGTM! {review['feedback']} ✓", auto_focus=True)

                # Commit & Merge vào main
                vtuber.trigger_state("WRITING")
                commit_prefix = "docs" if is_markdown else "feat"
                commit_msg = f"{commit_prefix}({branch_slug}): {ttitle.lower()}"
                entry = git_repo.commit(filepath, commit_msg, fake_clock.now_hhmm())

                type_terminal_command(studio, proj_name, f'git add {filepath} && git commit -m "{commit_msg}"', sfx, stop_event)
                studio.push_term_line(f"[{feat_branch} {entry['hash']}] {commit_msg}\n", "out")

                git_repo.checkout_branch("main")
                studio.push_branch_update(proj_name, "main")
                merge_entry = git_repo.commit(filepath, f"Merge branch '{feat_branch}' into main", fake_clock.now_hhmm(), is_merge=True)
                type_terminal_command(studio, proj_name, f"git checkout main && git merge --no-ff {feat_branch}", sfx, stop_event)
                studio.push_term_line(f"Merge made by the 'ort' strategy. ({merge_entry['hash']})\n", "out")

                if not is_markdown:
                    studio.push_chat_msg(
                        "pair", "coder", "@Coder",
                        f"Merged `{feat_branch}` -> `main` (`{merge_entry['hash']}`)",
                        auto_focus=True,
                    )

                studio.push_chat_typing("All caught up")
                studio.push_task_status(task_id, "done", f"{ttitle} ({base_name})")

                if is_markdown:
                    headings = [line.strip() for line in written_lines if line.strip().startswith("#")]
                    if headings:
                        previous_files_summary.append(f"- {filepath}: {', '.join(headings[:4])}")
                else:
                    defs = [line.strip() for line in written_lines if line.strip().startswith(("class ", "def "))]
                    if defs:
                        previous_files_summary.append(f"- {filepath}: {', '.join(defs[:6])}")

                if stop_event.wait(1.2):
                    return

            # Tổng kết graph log & git push cuối dự án
            show_fake_git_history_in_terminal(studio, proj_name, git_repo, sfx, stop_event)
            vtuber.trigger_state("PUSHING")
            studio.push_role_badge("● @Coder: PUSHING TO MAIN", "#8BE9FD")
            type_terminal_command(studio, proj_name, "git push -u origin main", sfx, stop_event)
            studio.push_term_line(f"To github.com:asmr-dev/{proj_name}.git\n", "out")
            studio.push_term_line(" * [new branch]      main -> main\n", "out")

            vtuber.trigger_state("SUCCESS")
            if obs_bridge is not None:
                obs_bridge.trigger_state("SUCCESS")
            latest = git_repo.recent_logs(1)[0]
            studio.push_chat_msg(
                "pair", "reviewer", "@Reviewer",
                f"Verified `git log --graph` — `main` is up to date at `{latest['hash']}`!",
                auto_focus=True,
            )
            studio.push_chat_msg("lounge", "pm", "@PM", f"Shoutout to @Coder & @Reviewer — `{proj_name}` (`{latest['hash']}`) is pushed to `main`! 🎉", auto_focus=False)
            studio.push_role_badge("● PROJECT PUSHED TO MAIN", "#50FA7B")
            if x_bridge is not None and x_bridge.can_post:
                x_bridge.post_tweet_async(
                    f"Just shipped `{proj_name}` ({latest['hash']}) to main during our late-night coding stream! "
                    f"Idea: {project['idea']} #CodingASMR #Python"
                )
            if github_bridge is not None and github_bridge.can_post:
                files_md = "\n".join(f"- `{fp}`" for fp in filepaths)
                github_bridge.create_issue_async(
                    title=f"[Sprint] Shipped `{proj_name}` ({latest['hash']})",
                    body=(
                        f"**Idea:** {project['idea']}\n\n"
                        f"**Head commit:** `{latest['hash']}`\n\n"
                        f"**Files:**\n{files_md}"
                    ),
                    labels=["sprint-log"],
                )
            if discord_bridge is not None and discord_bridge.can_post:
                discord_bridge.send_message_async(
                    f"🚀 **Sprint Shipped:** `{proj_name}` (`{latest['hash']}`)\n"
                    f"**Idea:** {project['idea']}\n"
                    f"**Files:** {', '.join(f'`{fp}`' for fp in filepaths)}"
                )
            if memory is not None:
                memory.remember_fact(f"sprint:{proj_name}", f"{latest['hash']} — {project['idea']}", category="sprint")
                memory.log_message("pair", "@Coder", f"Shipped {proj_name} ({latest['hash']})")
            if stop_event.wait(3.5):
                return
            _maybe_take_micro_break(studio, fake_clock, vtuber, stop_event)

        except Exception as e:  # noqa: BLE001 - top-level sprint loop: report any hiccup and restart the sprint
            if stop_event.is_set():
                break
            if llm_engine.code_llm is None:
                studio.push_term_line(f"\n[error] code_llm unavailable ({e}); stopping sprint loop.\n", "out")
                break
            vtuber.trigger_state("IDLE")
            studio.push_term_line(f"\n[warn] llama_cpp hiccup ({e}), restarting next sprint in 3s...\n", "out")
            if stop_event.wait(3.0):
                break
