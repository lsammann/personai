import pytest

from app import runlock


def test_a_second_holder_is_refused():
    """Without this two live writers could run at once (A5)."""
    with runlock.exclusive(), pytest.raises(runlock.Busy), runlock.exclusive():
        pass


def test_the_lock_is_released_on_normal_exit():
    """A lock kept after its block would refuse every later run."""
    with runlock.exclusive():
        pass
    with runlock.exclusive():
        pass


def test_the_lock_is_released_after_an_exception():
    """A crashed block must not leave the lock held for the rest of the process."""
    with pytest.raises(RuntimeError), runlock.exclusive():
        raise RuntimeError
    with runlock.exclusive():
        pass


def test_held_if_true_takes_the_lock():
    """A live run that skipped the lock could run beside another writer."""
    with runlock.held_if(True), pytest.raises(runlock.Busy), runlock.exclusive():
        pass


def test_held_if_false_leaves_the_lock_free():
    """A dry run that took the lock would refuse to start beside a live writer (L1)."""
    with runlock.held_if(False), runlock.exclusive():
        pass
