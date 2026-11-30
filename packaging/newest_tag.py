"""Usage: python packaging/newest_tag.py TAG < tags. Prints true when TAG is a stable vX.Y.Z tag at least as high as
every stable vX.Y.Z tag listed on stdin (one per line; refs/tags/ prefixes and other names are ignored), else false.
release.yml uses it so a backport release (v1.1.1 after v1.2.0) never becomes latest or rolls back the site, the
Homebrew tap or the Scoop bucket."""
import re
import sys

STABLE = re.compile(r"v([0-9]+)\.([0-9]+)\.([0-9]+)")


def version(tag):
    m = STABLE.fullmatch(tag.strip().removeprefix("refs/tags/"))
    return tuple(int(n) for n in m.groups()) if m else None


def is_newest(tag, tags):
    mine = version(tag)
    return mine is not None and all(v <= mine for v in map(version, tags) if v)


if __name__ == "__main__":
    print("true" if is_newest(sys.argv[1], sys.stdin.read().split()) else "false")
