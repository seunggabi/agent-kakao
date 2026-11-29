"""Compatibility shim: the code lives in errors, messages, backends and bridge. Old imports keep working."""
from .bridge import *  # noqa: F401,F403
from .errors import KakaoError  # noqa: F401
from .messages import *  # noqa: F401,F403
from .win32 import *  # noqa: F401,F403
