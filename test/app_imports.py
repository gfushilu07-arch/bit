"""Read direct system dependencies on the application build host only."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def imports(path):
    # Inspect locally built images on the builder only.
    sys.path.insert(0, str(ROOT / "bench/app_size"))
    from inspect_binary import pe, tool
    if sys.platform == "win32":
        info = pe(path)
        if info["external"]:
            raise ValueError("unlisted DLL")
        return set(info["imports"])
    if sys.platform == "linux":
        import re
        return set(re.findall(r"\(NEEDED\).*?\[(.*?)\]", tool("readelf", "-Wd", path)))
    libs = set()
    for line in tool("otool", "-L", path).splitlines()[1:]:
        key = line.strip().split(" (", 1)[0]
        if key == "@rpath/" + path.name:
            continue
        if not key.startswith(("/usr/lib/", "/System/Library/")):
            raise ValueError("unexpected macOS dependency")
        libs.add(Path(key).name)
    return libs
