"""Module boundaries: pure text logic stays free of Win32, policy talks to the platform backend only through public
methods and the backends package, and the old agent_kakao.core and agent_kakao.win32 imports keep working."""
import ast
import pathlib

PKG = pathlib.Path(__file__).resolve().parent.parent / "agent_kakao"


def imports(name):
    tree = ast.parse((PKG / f"{name}.py").read_text("utf-8"))
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = ("." * node.level) + (node.module or "")
            found.add(base)
            if node.level:  # "from .. import bridge" and "from .backends import windows" name a module too
                found |= {base + ("" if base.endswith(".") else ".") + a.name for a in node.names}
    return found


assert imports("errors") == set(), "errors imports nothing"
assert imports("messages") <= {"re", "datetime"}, f"messages must stay pure: {imports('messages')}"
assert "ctypes" not in imports("logs"), "logs must stay pure"
for backend in ("backends/__init__", "backends/windows", "backends/macos", "backends/ax", "backends/macos_probe",
                "backends/macboard", "backends/macinput", "backends/maclists",
                "backends/ocr", "backends/vision", "backends/winocr", "backends/winlogin", "backends/maclogin",
                "backends/xsignals", "backends/winsignals", "backends/winflash"):
    assert not imports(backend) & {"..bridge", "..cli", "..core", "..win32"}, f"{backend} knows nothing of policy or the CLI"
assert ".cli" not in imports("bridge"), "bridge does not depend on the CLI"
assert not imports("bridge") & {".win32", ".backends.windows", ".backends.macos"}, "bridge picks its backend through backends"

# Bridge and the CLI use the backend and Bridge through public names only.
for name, owner in (("bridge", "self.win."), ("cli", "bridge.win."), ("cli", "bridge.")):
    text = (PKG / f"{name}.py").read_text("utf-8")
    leaks = sorted({line.strip() for line in text.splitlines() if f"{owner}_" in line})
    assert not leaks, f"{name} reaches into private members through {owner}: {leaks[:3]}"

import sys  # noqa: E402

for mod in [m for m in sys.modules if m == "agent_kakao" or m.startswith("agent_kakao.")]:
    del sys.modules[mod]
import agent_kakao.backends  # noqa: E402,F401

assert "agent_kakao.backends.windows" not in sys.modules and "agent_kakao.backends.macos" not in sys.modules, \
    "importing agent_kakao.backends loads no backend"

from agent_kakao import core, win32  # noqa: E402
from agent_kakao.backends import windows  # noqa: E402
from agent_kakao.bridge import Bridge  # noqa: E402
from agent_kakao.errors import KakaoError  # noqa: E402
from agent_kakao.messages import parse  # noqa: E402

assert core.Bridge is Bridge and core.KakaoError is KakaoError and core.parse is parse, "core re-exports the same objects"
for old in ("CONFIG", "DATA", "KINDS", "TESTED_KAKAO", "Win32", "approve_dialog", "new_since", "overview",
            "same_text", "search_messages", "truncated", "when"):
    assert hasattr(core, old), f"agent_kakao.core.{old} went missing"
assert win32.Win32 is windows.Win32 and core.Win32 is windows.Win32, "agent_kakao.win32 and core still give the Windows backend"
assert win32.approve_dialog is windows.approve_dialog and core.approve_dialog is windows.approve_dialog, \
    "agent_kakao.win32 and core still give the Windows approve dialog"
print("agent-kakao modules check ok")
