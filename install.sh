#!/bin/sh
# Installs the latest stable release of agent-kakao on macOS (never main): with Homebrew when present,
# otherwise with pipx (or pip --user when pipx is missing) from the release tag's tarball, then runs doctor.
# Download, read, then run: sh install.sh. Safe to run again. Needs no sudo.
set -eu

api="https://api.github.com/repos/seunggabi/agent-kakao/releases/latest"

if [ "$(uname -s)" != "Darwin" ]; then
    echo "install.sh is for macOS. On Windows use install.ps1 (see README.en.md)." >&2
    exit 1
fi

installed=
if command -v brew >/dev/null 2>&1; then
    existing=$(command -v agent-kakao || true)
    if brew install seunggabi/tap/agent-kakao; then
        installed=brew
        case "$existing" in
            ""|"$(brew --prefix)"/*) ;;
            *)
                echo "Note: an earlier pip or pipx copy of agent-kakao is still at $existing."
                echo "Whichever comes first on PATH runs. Remove the old one with"
                echo "  pipx uninstall agent-kakao    (or: python3 -m pip uninstall agent-kakao)"
                ;;
        esac
    else
        echo "brew install failed; falling back to pipx or pip." >&2
    fi
fi

if [ -z "$installed" ]; then
    if ! command -v python3 >/dev/null 2>&1; then
        echo "Python 3.11 or later is needed: brew install python@3.12" >&2
        exit 1
    fi
    version=$(python3 -c "import sys; print('%d.%d' % sys.version_info[:2])")
    if ! python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"; then
        echo "Python $version is too old; agent-kakao needs 3.11 or later." >&2
        exit 1
    fi

    # The latest stable release's tag (GitHub never lists a pre-release as latest), checked as vX.Y.Z.
    # curl's and the parser's own error text land in $why, so the failure says what went wrong.
    why=$(mktemp)
    tag=$( { curl -fsSL -H "Accept: application/vnd.github+json" "$api" || echo "curl exit $?" >&2; } 2>>"$why" | python3 -c "
import json, re, sys
body = sys.stdin.read()
try:
    release = json.loads(body)
    tag = release.get('tag_name', '')
except (ValueError, AttributeError):
    sys.exit('the API did not answer with a release' if body else 'no answer from the API')
if 'message' in release and not tag:
    sys.exit('GitHub API: %s' % release['message'])
if not isinstance(tag, str) or not re.fullmatch(r'v[0-9]+[.][0-9]+[.][0-9]+', tag):
    sys.exit('unexpected tag %r' % (tag,))
print(tag)
" 2>>"$why") || tag=
    if [ -z "$tag" ]; then
        echo "Could not look up the latest agent-kakao release at $api: $(tr '\n' ' ' < "$why")" >&2
        rm -f "$why"
        echo "Pick a version on https://github.com/seunggabi/agent-kakao/releases and install it by hand:" >&2
        echo "  pipx install https://github.com/seunggabi/agent-kakao/archive/refs/tags/vX.Y.Z.tar.gz" >&2
        exit 1
    fi
    rm -f "$why"
    source="https://github.com/seunggabi/agent-kakao/archive/refs/tags/$tag.tar.gz"
    echo "Installing agent-kakao $tag from $source"

    if command -v pipx >/dev/null 2>&1; then
        if ! pipx install --force "$source"; then
            echo "pipx could not install agent-kakao. If an older install is in the way, remove it and install again" >&2
            echo "(your settings in ~/.agent-kakao stay):" >&2
            echo "  pipx uninstall agent-kakao && pipx install $source" >&2
            exit 1
        fi
    else
        if ! python3 -m pip install --user --upgrade "$source"; then
            echo "pip install --user failed. An externally managed Python (PEP 668), such as Homebrew's, refuses it." >&2
            echo "Install pipx (brew install pipx), then run this script again." >&2
            exit 1
        fi
        scripts=$(python3 -c "import sysconfig; print(sysconfig.get_path('scripts', 'posix_user'))")
        case ":$PATH:" in
            *":$scripts:"*) ;;
            *)
                echo "Add $scripts to your PATH to use agent-kakao in new terminals, for example:"
                echo "  echo 'export PATH=\"$scripts:\$PATH\"' >> ~/.zshrc"
                PATH="$scripts:$PATH"
                ;;
        esac
    fi
fi

echo
doctor_out=$(agent-kakao doctor) || true
printf '%s\n' "$doctor_out"
if printf '%s' "$doctor_out" | python3 -c "
import json, sys
checks = json.load(sys.stdin).get('data', {}).get('checks', [])
sys.exit(0 if any(c.get('check') == 'accessibility' and not c.get('ok') for c in checks) else 1)
" 2>/dev/null; then
    echo
    echo "agent-kakao needs the Accessibility permission for the app that runs it"
    echo "(Terminal, iTerm, or your MCP client such as Claude Code or Claude Desktop):"
    echo "System Settings > Privacy & Security > Accessibility. Switch that app on, restart it, then run agent-kakao doctor again."
fi
echo
echo "Next: agent-kakao init    (set up your own chat and the sending switch)"
