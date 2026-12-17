"""One desktop writer (or stopped-store backup) per data directory."""
import errno
import os
from contextlib import contextmanager

from .inventory import linked


@contextmanager
def workspace_lock(root):
    root.mkdir(parents=True, exist_ok=True)
    path = root / ".structuralab.lock"
    if path.is_symlink() or (path.exists() and (linked(path) or not path.is_file())):
        raise RuntimeError("Unexpected workspace lock file")
    with path.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0, os.SEEK_END)
                if not handle.tell():
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise RuntimeError("Data directory in use. Stop its StructuraLab instance first.") from error
            raise
        yield

