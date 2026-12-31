# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: D100, D101, D102, D103, D107 - pydocstyle is not enforced
# ruff: noqa: FBT001, FBT002 - established boolean APIs/call sites
# ruff: noqa: S101 - asserts are standard in tests/experiments
# ruff: noqa: ANN401 - Any at dynamic/optional dependency boundaries
from typing import Any, cast
lazy import tkinter as tk

from source.ui.animator import Animator, ease_in_out, ease_out_cubic, lerp_color


class FakeRoot:
    def __init__(self) -> None:
        self.cancelled: list[str] = []

    def after(self, _ms: int, _fn: Any) -> str:
        return "after#1"

    def after_cancel(self, ident: str) -> None:
        self.cancelled.append(ident)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def make(enabled: bool = True) -> tuple[Animator, Clock, FakeRoot]:
    clock = Clock()
    root = FakeRoot()
    fake_root = cast("tk.Misc", cast("object", root))
    animator = Animator(fake_root, clock=clock, enabled=enabled)
    return animator, clock, root


def test_easing_bounds() -> None:
    for fn in (ease_out_cubic, ease_in_out):
        assert fn(0.0) == 0.0
        assert fn(1.0) == 1.0


def test_lerp_color() -> None:
    assert lerp_color("#000000", "#ffffff", 0.0) == "#000000"
    assert lerp_color("#000000", "#ffffff", 1.0) == "#ffffff"
    assert lerp_color("#000000", "#ffffff", 2.0) == "#ffffff"
    assert lerp_color("red", "#ffffff", 0.5) == "#ffffff"


def test_tween_runs_to_completion() -> None:
    anim, clock, _ = make()
    values: list[float] = []
    done: list[bool] = []
    anim.animate("k", 100, values.append, on_done=lambda: done.append(True))
    clock.now = 0.05
    anim.step()
    assert 0.0 < values[-1] < 1.0
    clock.now = 0.2
    anim.step()
    assert values[-1] == 1.0
    assert done == [True]
    assert anim.active_count() == 0


def test_same_key_replaces_tween() -> None:
    anim, _, _ = make()
    anim.animate("k", 100, lambda _v: None)
    anim.animate("k", 100, lambda _v: None)
    assert anim.active_count() == 1


def test_disabled_jumps_to_end() -> None:
    anim, _, _ = make(enabled=False)
    values: list[float] = []
    anim.animate("k", 100, values.append)
    assert values == [1.0]
    assert anim.active_count() == 0


def test_cancel_all() -> None:
    anim, _, root = make()
    anim.animate("k", 100, lambda _v: None)
    anim.cancel_all()
    assert anim.active_count() == 0
    assert root.cancelled == ["after#1"]
