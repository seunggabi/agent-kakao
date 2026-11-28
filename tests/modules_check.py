"""Module boundaries: pure text logic stays free of Win32, policy talks to Win32 only through public methods,
and the old agent_kakao.core imports keep working."""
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
            found.add(("." * node.level) + (node.module or ""))
    return found


assert imports("errors") == set(), "errors imports nothing"
assert imports("messages") <= {"re", "datetime"}, f"messages must stay pure: {imports('messages')}"
assert "ctypes" not in imports("logs"), "logs must stay pure"
assert ".bridge" not in imports("win32") and ".cli" not in imports("win32"), "win32 knows nothing of policy or the CLI"
assert ".cli" not in imports("bridge"), "bridge does not depend on the CLI"

# Bridge and the CLI use Win32 and Bridge through public names only.
for name, owner in (("bridge", "self.win."), ("cli", "bridge.win."), ("cli", "bridge.")):
    text = (PKG / f"{name}.py").read_text("utf-8")
    leaks = sorted({line.strip() for line in text.splitlines() if f"{owner}_" in line})
    assert not leaks, f"{name} reaches into private members through {owner}: {leaks[:3]}"

from agent_kakao import core  # noqa: E402
from agent_kakao.bridge import Bridge  # noqa: E402
from agent_kakao.errors import KakaoError  # noqa: E402
from agent_kakao.messages import parse  # noqa: E402

assert core.Bridge is Bridge and core.KakaoError is KakaoError and core.parse is parse, "core re-exports the same objects"
for old in ("CONFIG", "DATA", "KINDS", "TESTED_KAKAO", "Win32", "approve_dialog", "new_since", "overview",
            "same_text", "search_messages", "truncated", "when"):
    assert hasattr(core, old), f"agent_kakao.core.{old} went missing"
print("agent-kakao modules check ok")
