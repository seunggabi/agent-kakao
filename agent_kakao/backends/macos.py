"""KakaoTalk for macOS automation. Not written yet: see https://github.com/seunggabi/agent-kakao/issues/5."""
from ..errors import KakaoError


class MacOS:
    def __init__(self):
        raise KakaoError("unsupported_platform", "the macOS backend is in progress (issue #5); KakaoTalk for Windows only for now")
