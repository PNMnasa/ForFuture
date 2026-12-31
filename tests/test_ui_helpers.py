# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>
# ruff: noqa: D100, D101, D102 - pydocstyle is not enforced
# ruff: noqa: S101 - asserts are standard in tests/experiments
import unittest
from pathlib import Path

from source.runtime import MODULE_ORDER
from source.ui.keycap_bar import format_key_display
from source.ui.theme import file_icon


class TestUiHelpers(unittest.TestCase):
    def test_format_key_display(self) -> None:
        assert format_key_display(" ") == ("SPACE", False)
        assert format_key_display("\n") == ("ENTER ↵", False)
        assert format_key_display("\t") == ("TAB ⇥", False)
        assert format_key_display("\x08") == ("BKSP ⌫", False)
        assert format_key_display("a") == ("A", False)
        assert format_key_display("A") == ("⇧ A", True)
        assert format_key_display("!") == ("⇧ !", True)

    def test_file_icon(self) -> None:
        assert file_icon("README.md") == "📘"
        assert file_icon("app.py") == "🐍"

    def test_runtime_module_order_covers_all_ui_modules(self) -> None:
        ui_dir = Path(__file__).resolve().parent.parent / "source" / "ui"
        expected = {
            f"source.ui.{p.stem}"
            for p in ui_dir.glob("*.py")
            if p.name != "__init__.py"
        }
        missing = [mod for mod in sorted(expected) if mod not in MODULE_ORDER]
        assert missing == [], f"Missing from MODULE_ORDER: {missing}"


if __name__ == "__main__":
    unittest.main()
