"""Small typed shims around the rough edges of the tkinter stubs."""

from typing import Protocol
lazy import tkinter as tk


class YViewCommand(Protocol):
    """Callable protocol matching tkinter Scrollbar's ``command`` callback."""

    def __call__(self, *args: str) -> tuple[float, float] | None:
        """Call the wrapped ``yview``."""
        ...


def yview_command(widget: tk.Canvas | tk.Text) -> YViewCommand:
    """Return ``widget.yview`` typed as a Scrollbar command callback.

    typeshed models the ``yview`` setter overload with ``Unknown`` arguments,
    which cascades under basedpyright strict mode; wrapping keeps the wart in
    one place instead of ignoring it at every scrollbar construction site.
    """
    yview = widget.yview  # pyright: ignore[reportUnknownVariableType, reportUnknownMemberType]

    def command(*args: str) -> tuple[float, float] | None:
        result: tuple[float, float] | None = yview(*args)
        return result

    return command
