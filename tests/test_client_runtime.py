# pyright: reportPrivateUsage=false
import ast
from pathlib import Path

import pytest

from dova.runtime import (
    MODULE_ORDER,
    _discover_modules,
    _top_level_imports,
    discover_module_order,
    module_dependencies,
)


def test_discover_modules_maps_package_tree() -> None:
    modules = _discover_modules()
    assert "dova.runtime" not in modules
    assert "dova.client.main" in modules
    assert "dova.client.ui.studio_ui" in modules
    # __init__.py and __pycache__ never produce reloadable modules.
    assert not any(name.endswith(".__init__") for name in modules)
    assert all(path.suffix == ".py" and path.is_file() for path in modules.values())


def test_discover_modules_paths_resolve_to_dova_files() -> None:
    modules = _discover_modules()
    dova_root = Path(__file__).resolve().parent.parent / "dova"
    for name, path in modules.items():
        assert path.is_relative_to(dova_root)
        assert name == ".".join(("dova", *path.relative_to(dova_root).with_suffix("").parts))


def test_top_level_imports_skips_function_bodies() -> None:
    tree = ast.parse(
        "import json\n"
        "from pathlib import Path\n"
        "\n"
        "def runner():\n"
        "    import os\n"
        "\n"
        "    return os\n"
        "\n"
        "class Widget:\n"
        "    import re\n"
        "\n"
        "    handler = lambda: importlib  # lambda bodies are skipped\n",
    )
    found = {ast.unparse(node) for node in _top_level_imports(tree)}
    assert found == {"import json", "from pathlib import Path", "import re"}


def test_module_dependencies_edges_follow_top_level_imports() -> None:
    deps = module_dependencies()
    # studio_ui imports its panes at import time, so the graph must order them first.
    assert "dova.client.ui.animator" in deps["dova.client.ui.studio_ui"]
    # Every edge points at a discovered module and never at the module itself.
    for name, edges in deps.items():
        for dep in edges:
            assert dep in deps
            assert dep != name
    assert "dova.runtime" not in deps


def test_module_order_places_dependencies_first() -> None:
    position = {name: index for index, name in enumerate(MODULE_ORDER)}
    for module, deps in module_dependencies().items():
        for dep in deps:
            assert position[dep] < position[module], f"{dep} must reload before {module}"


def test_module_order_is_a_full_topological_sort() -> None:
    modules = _discover_modules()
    assert set(MODULE_ORDER) == set(modules)
    assert discover_module_order() == MODULE_ORDER


def test_discover_module_order_raises_on_cycle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dova.runtime.module_dependencies", lambda: {"a": {"b"}, "b": {"a"}})
    with pytest.raises(RuntimeError, match="circular import-time dependency"):
        discover_module_order()
