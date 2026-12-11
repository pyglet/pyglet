import os
import subprocess
import sys

import pytest
pytestmark = pytest.mark.skipif(
    sys.platform == "emscripten",
    reason="Pyodide cannot start a separate Python process.",
)

DOC_BUILD_IMPORT = """
import pyglet
pyglet.compat_platform = {platform!r}
import pyglet.graphics.api.gl
import pyglet.image
import pyglet.media
import pyglet.window.camera
"""


# win32 is left out: its bindings need ctypes names that only exist on Windows.
@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_public_imports_in_doc_build(platform: str) -> None:
    """Public modules must import with PYGLET_DOC_BUILD=1 so Sphinx can inspect them (#1568)."""
    env = {**os.environ, "PYGLET_DOC_BUILD": "1"}
    result = subprocess.run(
        [sys.executable, "-c", DOC_BUILD_IMPORT.format(platform=platform)],
        env=env, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
