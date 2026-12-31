"""One at a time, across all processes of this site. For work that takes longer than the database may stay locked."""
import time
from contextlib import contextmanager

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt


class Busy(Exception):
    """Somebody else held it all the time."""


def _try(file):
    try:
        if fcntl:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        return True
    except OSError:
        return False


@contextmanager
def hold(path, wait=20):
    """Hold a lock file. It is let go when the block or the whole process ends. Raises Busy after so many seconds."""
    end = time.monotonic() + wait
    with open(path, 'ab+') as file:
        while not _try(file):
            if time.monotonic() > end:
                raise Busy(str(path))
            time.sleep(0.05)
        try:
            yield
        finally:
            if fcntl:
                fcntl.flock(file, fcntl.LOCK_UN)
            else:
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
