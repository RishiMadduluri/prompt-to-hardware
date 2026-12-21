"""prompt-to-hardware: one prompt to a buildable gripper or hand."""
import os
import sys

# Headless rendering on Linux. macOS and Windows reject "egl", so MuJoCo picks its own backend there.
# Runs on any `import p2h...`, before anything imports mujoco.
if sys.platform.startswith("linux"):
    os.environ.setdefault("MUJOCO_GL", "egl")
