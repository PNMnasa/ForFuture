from typing import cast
lazy import tkinter as tk

from dova.client.ui.tk_utils import yview_command


class FakeYViewWidget:
    """Stands in for tk.Canvas/tk.Text: only the ``yview`` method is touched."""

    def __init__(self, visible: tuple[float, float] | None) -> None:
        self.visible = visible
        self.calls: list[tuple[str, ...]] = []

    def yview(self, *args: str) -> tuple[float, float] | None:
        self.calls.append(args)
        return self.visible


def test_yview_command_forwards_args_and_result() -> None:
    fake = FakeYViewWidget((0.25, 0.75))
    command = yview_command(cast("tk.Canvas", fake))
    assert command("moveto", "0.25") == (0.25, 0.75)
    assert fake.calls == [("moveto", "0.25")]


def test_yview_command_allows_none_result() -> None:
    fake = FakeYViewWidget(None)
    command = yview_command(cast("tk.Text", fake))
    assert command() is None
    assert fake.calls == [()]
