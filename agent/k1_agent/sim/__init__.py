"""The simulated arm: a simple one (server), one with real physics (physics), and what stands on the table (scene, sophia)."""
import os
import sys

# MuJoCo reads this when it is first imported. Without a screen (a server) it has to draw with EGL, which works with
# or without a graphics card; set MUJOCO_GL yourself to choose another way, such as osmesa.
if sys.platform == "linux" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    os.environ.setdefault("MUJOCO_GL", "egl")
