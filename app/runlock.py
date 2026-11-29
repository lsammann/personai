"""One live writer at a time: an OS file lock on `config.LOCK_PATH` (A5)."""

from __future__ import annotations

import fcntl
from collections.abc import Generator
from contextlib import AbstractContextManager, contextmanager, nullcontext

from app import config


class Busy(Exception):
    """Another live writer holds the lock."""


@contextmanager
def exclusive() -> Generator[None]:
    """Hold the lock for the block; raises `Busy` at once if it is taken."""
    path = config.LOCK_PATH
    # Never removed: a waiter on a deleted inode would hold an unseen lock
    # (step 5 finding 5).
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Busy(
                f"another live writer holds {path}; fuser {path} shows its pid"
            ) from None
        # Closing the handle releases the lock, on an exception too (step 5 C1).
        yield


def held_if(take: bool) -> AbstractContextManager[None]:
    """`exclusive()` when this run writes, else a no-op."""
    return exclusive() if take else nullcontext()
