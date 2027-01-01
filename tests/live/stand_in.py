"""The CLI under test, with the live suite's stand-in messages read as someone else's. macOS only; see live_check.py.

live_check.py runs this file with the Python of the CLI under test. Everything stays real (sending, reading the window,
waiting, replying) but one thing: a message of your own that starts with MARK gets a made-up sender.
"""
import json
import sys

MARK = "[agent-kakao test] stand-in "
NAME = "가상 상대"


def install(macos, told=lambda: None):
    """Wrap the one place where the macOS backend names senders; told() is called on every read of the room."""
    real = macos.assign_senders

    def assign_senders(rows):
        real(rows)
        below = None  # the own message right under this one, when nothing is between them
        for row in reversed(rows):
            if row["kind"] != "message" or not row["own"]:
                below = None
                continue
            if macos._norm(row["body"]).strip().startswith(MARK):
                row["sender"], row["sender_source"] = NAME, "explicit"
            # KakaoTalk shows one time for your own messages of a minute; between two people each has its own.
            if below and not row["time"] and below["sender"] != row["sender"]:
                row["time"] = below["time"]
            below = row
        told()
        return rows
    macos.assign_senders = assign_senders


if __name__ == "__main__":
    from agent_kakao import cli
    from agent_kakao.backends import macos
    install(macos, lambda: print(json.dumps({"type": "stand_in_read"}), file=sys.stderr, flush=True))
    cli.main()
