import functools
import os
import sys
import time
from contextlib import contextmanager


@contextmanager
def undo_step(doc, *, merge=False, label=None):
    """Commit history only on success. Nested edits share the outer rollback point. `label` names the step in
    Undo History; without one, the calling function does."""
    label = label or sys._getframe(2).f_code.co_name        # 0 here, 1 __enter__, 2 the caller
    if doc._depth:
        if doc._step_label in (None, "wrapper"):
            doc._step_label = label
        yield
        return
    doc._step_label = label
    snapshot = doc._history_snapshot()
    doc._prior_scales = None
    doc._depth += 1
    try:
        yield
    except Exception:
        # No eviction or redo disposal until commit: even a failed operation
        # at the cap must leave the old history (including spill files) intact.
        try:
            doc._reopen(snapshot)
        finally:
            doc._discard(snapshot)
        raise
    else:
        if merge:
            # The preceding scale change already owns the undo checkpoint.
            doc._discard(snapshot)
            doc.revision += 1
        else:
            doc._record(snapshot, doc._step_label)
    finally:
        doc._depth -= 1


def mutates(fn):
    """Checkpoint for undo before a top-level mutating Document method."""
    @functools.wraps(fn)
    def wrapper(self, *a, **kw):
        with undo_step(self, label=fn.__name__):
            return fn(self, *a, **kw)
    return wrapper


def replace_file(src, dst, check=None):
    """os.replace that waits up to a second for a lock to go. On Windows a virus scanner or a sync program can hold
    a file for a moment just after it was written. `check` runs before each attempt and may raise."""
    for delay in (.02, .05, .1, .2, .3, .33, None):
        if check:
            check()
        try:
            return os.replace(src, dst)
        except PermissionError:
            if os.name != "nt" or delay is None:
                raise
            time.sleep(delay)
