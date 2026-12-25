from __future__ import annotations

import unittest
from pathlib import Path

from source.ui.keycap_bar import format_key_display
from source.ui.theme import file_icon


class TestUiHelpers(unittest.TestCase):
    def test_format_key_display(self) -> None:
        self.assertEqual(format_key_display(" "), ("SPACE", False))
        self.assertEqual(format_key_display("\n"), ("ENTER ↵", False))
        self.assertEqual(format_key_display("\t"), ("TAB ⇥", False))
        self.assertEqual(format_key_display("\b"), ("BKSP ⌫", False))
        self.assertEqual(format_key_display("a"), ("A", False))
        self.assertEqual(format_key_display("A"), ("⇧ A", True))
        self.assertEqual(format_key_display("!"), ("⇧ !", True))

    def test_file_icon(self) -> None:
        self.assertEqual(file_icon("README.md"), "📘")
        self.assertEqual(file_icon("app.py"), "🐍")

    def test_runtime_module_order_covers_all_ui_modules(self) -> None:
        ui_dir = Path(__file__).resolve().parent.parent / "source" / "ui"
        expected = {
            f"source.ui.{p.stem}"
            for p in ui_dir.glob("*.py")
            if p.name != "__init__.py"
        }
        runtime_src = (ui_dir.parent / "runtime.py").read_text(encoding="utf-8")
        missing = [mod for mod in sorted(expected) if f'"{mod}"' not in runtime_src]
        self.assertEqual(missing, [], f"Missing from MODULE_ORDER: {missing}")


if __name__ == "__main__":
    unittest.main()
