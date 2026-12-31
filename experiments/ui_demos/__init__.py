# Copyright (c) 2026 Mai Ngọc Phong <maingocphong216@gmail.com>

"""UI Demos & Previews.

Scripted demonstrations of the Studio UI without loading models.
Run: python -m experiments.ui_demos.animation_preview [--no-anim]
"""

from .animation_preview import main as run_animation_preview

__all__ = ["run_animation_preview"]
