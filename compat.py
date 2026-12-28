"""Дрібниці, у яких macOS/Linux і Windows поводяться по-різному. Спільне для всіх скриптів."""
import os
import sys

WINDOWS = os.name == "nt"
PYTHON = "python" if WINDOWS else "python3"  # як запускати скрипти, для підказок користувачу


def setup_console():
    """Щоб друк не падав, коли кодування консолі чи файлу не має потрібних символів."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")


def enable_ansi():
    """Вмикає ANSI-послідовності в консолі Windows. Повертає False, якщо консоль їх не підтримує."""
    if not WINDOWS:
        return True
    import ctypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
    mode = ctypes.c_uint32()
    if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        return False
    return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
