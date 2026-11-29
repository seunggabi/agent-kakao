"""Compatibility shim: the Windows backend lives in backends/windows.py. Old imports keep working."""
from .backends.windows import *  # noqa: F401,F403
from .backends.windows import Win32, approve_dialog  # noqa: F401
