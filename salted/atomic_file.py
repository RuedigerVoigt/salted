#!/usr/bin/python3

"""
Create the temporary file for replacing a file atomically.
~~~~~~~~~~~~~~~~~~~~~
Source: https://github.com/RuedigerVoigt/salted
(c) 2020-2026 Rüdiger Voigt and contributors
Released under the Apache License 2.0
"""

import os
import pathlib
import secrets
import stat


def create_temporary_sibling(
        target: pathlib.Path) -> tuple[int, pathlib.Path]:
    """Create a new, empty temporary file next to target.

    The caller fills it and moves it onto target with os.replace(), which is
    atomic on the same filesystem: a reader never sees a half-written file,
    and a failure leaves target untouched.

    The name is random and the file is created exclusively, so an existing
    file is never overwritten or deleted, and runs writing the same target
    at the same time each get their own temporary file.

    If target exists, the temporary file gets its permissions, so replacing
    an owner-only file keeps it owner-only. Otherwise the operating system
    applies the umask, as for any new file; the umask is never changed. The
    owner can always read and write the result, since writing it needs that.

    Args:
        target: The file that will be replaced.

    Returns:
        A file descriptor open for writing and the temporary file's path.

    Raises:
        OSError: If the file cannot be created.
    """
    try:
        mode: int | None = (stat.S_IMODE(target.stat().st_mode)
                            | stat.S_IRUSR | stat.S_IWUSR)
    except FileNotFoundError:
        mode = None
    temporary = target.with_name(
        f'.{target.name}.{secrets.token_hex(8)}.tmp')
    handle = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0),
        0o666 if mode is None else mode)
    if mode is not None:
        # os.open applied the umask: give back what it removed.
        try:
            os.chmod(temporary, mode)
        except OSError:
            os.close(handle)
            os.unlink(temporary)
            raise
    return handle, temporary
