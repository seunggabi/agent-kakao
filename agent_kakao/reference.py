"""Builds docs/COMMANDS.md from the CLI's own definitions, so the reference never drifts from the code.

Run `python -m agent_kakao.reference > docs/COMMANDS.md`; tests/docs_check.py fails when the file is stale.
"""
import argparse

from . import cli

CATEGORIES = [
    ("Read and understand", ["status", "rooms", "folders", "members", "read", "history", "full", "recent", "missed", "unread", "search", "digest",
                             "todos", "stats", "export", "style", "screenshot", "photo", "ocr", "files", "open-windows"]),
    ("Send and change", ["send", "send-result", "send-file", "ask", "wait", "edit", "unsend", "schedule", "queue", "cancel",
                         "flush", "run"]),
    ("Automate", ["watch", "autoreply"]),
    ("Organize rooms", ["room", "leave", "channels", "leave-channels"]),
    ("Set up and health", ["init", "add", "remove", "allow-any", "safe-mode", "doctor", "selftest", "reset", "self-update", "skills", "mcp"]),
]


def _subparsers():
    parser = cli.parser()
    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return action.choices, {a.dest: a.help for a in action._choices_actions}


def _usage(name, sub):
    parts = []
    for a in sub._actions:
        if isinstance(a, argparse._HelpAction):
            continue
        if a.option_strings:
            flag = a.option_strings[-1]
            parts.append(f"[{flag}]" if a.nargs == 0 else f"[{flag} {a.dest.upper()}]")
        else:
            parts.append(f"[{a.dest}]" if a.nargs == "?" else f"<{a.dest}>")
    return " ".join([f"agent-kakao {name}", *parts])


def build():
    subs, helps = _subparsers()
    listed = [n for _, names in CATEGORIES for n in names]
    missing = sorted(set(subs) - set(listed))
    lines = ["# Command reference", "",
             "Generated from the CLI by `python -m agent_kakao.reference`. Do not edit by hand.", "",
             "Every command prints one JSON envelope. **MCP** shows the tool name when the command is also an MCP tool; "
             "CLI-only commands change the allowlist, run commands, or need a person watching.", ""]
    for title, names in CATEGORIES + ([("Other", missing)] if missing else []):
        lines += [f"## {title}", "", "| Command | MCP | What it does |", "|---|---|---|"]
        for name in names:
            if name not in subs:
                continue
            spec = cli.COMMANDS.get(name)
            tool = f"`kakao_{name.replace('-', '_')}`" if spec and spec[1] else "CLI only"
            lines.append(f"| `{name}` | {tool} | {helps.get(name, '')} |")
        lines.append("")
        for name in names:
            if name not in subs:
                continue
            sub = subs[name]
            lines += [f"### {name}", "", "```text", _usage(name, sub), "```", ""]
            options = [a for a in sub._actions if not isinstance(a, argparse._HelpAction) and a.help]
            for a in options:
                label = ", ".join(a.option_strings) if a.option_strings else a.dest
                lines.append(f"- `{label}`: {a.help}")
            if options:
                lines.append("")
    return "\n".join(lines).rstrip() + "\n"


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    print(build(), end="")
