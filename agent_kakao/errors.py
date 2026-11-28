"""The one error type every layer raises: a stable code agents branch on, plus a detail."""


class KakaoError(Exception):
    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
