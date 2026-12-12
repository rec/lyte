"""Read diagnostic controls from a local console."""

import os
import select
import sys
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import TextIO

UP_KEY = '\x1b[A'
DOWN_KEY = '\x1b[B'


@contextmanager
def key_input(
    stream: TextIO, *, polling: bool = False
) -> Generator[Callable[[], str | None]]:
    if sys.platform == 'win32':
        import msvcrt

        def read_console() -> str | None:
            if polling and not msvcrt.kbhit():
                return None
            key = msvcrt.getwch()
            if key in ('\x00', '\xe0'):
                return {'H': UP_KEY, 'P': DOWN_KEY}.get(msvcrt.getwch(), '')
            return key

        yield read_console
        return

    import termios
    import tty

    fd = stream.fileno()
    settings = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        yield lambda: read_key(fd, polling=polling)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, settings)


def read_key(fd: int, *, polling: bool = False) -> str | None:
    if polling and not select.select([fd], [], [], 0)[0]:
        return None
    data = os.read(fd, 1)
    if not data:
        raise EOFError('Console input closed')
    if data == b'\x1b':
        deadline = time.monotonic() + 0.03
        while len(data) < 3:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                break
            if not (part := os.read(fd, 3 - len(data))):
                raise EOFError('Console input closed')
            data += part
            if not data.startswith(b'\x1b['):
                break
    return data.decode('ascii', errors='replace')
