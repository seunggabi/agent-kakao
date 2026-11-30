"""Write the Scoop manifest for a release: python packaging/scoop/bump.py TEMPLATE OUT VERSION SHA256

TEMPLATE is packaging/scoop/agent-kakao.json; only version, url and hash change. release.yml writes the result to
bucket/agent-kakao.json in seunggabi/scoop-bucket."""
import json
import pathlib
import re
import sys

template, out, version, sha256 = sys.argv[1:]
if not re.fullmatch(r"\d+\.\d+\.\d+", version):
    raise SystemExit(f"not a stable version: {version}")
if not re.fullmatch(r"[0-9a-f]{64}", sha256):
    raise SystemExit(f"not a SHA-256: {sha256}")
manifest = json.loads(pathlib.Path(template).read_text("utf-8"))
manifest["version"] = version
manifest["architecture"]["64bit"] = {
    "url": f"https://github.com/seunggabi/agent-kakao/releases/download/v{version}/agent-kakao.exe", "hash": sha256}
path = pathlib.Path(out)
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(manifest, indent=4, ensure_ascii=False) + "\n", "utf-8", newline="\n")
print(f"{out}: {version} {sha256}")
