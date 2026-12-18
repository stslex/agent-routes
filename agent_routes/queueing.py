"""FIFO admission across supervisors that share a local route and state directory."""

import fcntl
from contextlib import contextmanager

from . import config, history


def _alive(run_id):
    # The kernel releases this lock even when a supervisor dies mid-run.
    try:
        batch = history.directory(run_id)
    except ValueError:
        return False
    return history.supervisor_alive(batch)


def _capacity(route, fallback):
    # Every supervisor uses the same live limit. An unavailable route will
    # fail the dispatch-time plan check without interrupting active workers.
    try:
        return config.load().routes[route].limit
    except (OSError, ValueError, KeyError):
        return fallback


@contextmanager
def admission(batch, route, limit):
    """Admit batches in readiness order, and workers within each batch in assignment order."""
    root = batch.parent / ".queues" / route
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / "runs.json"

    def claim(active, waiting):
        # Contention must not block the supervisor's event loop or cancellation.
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None  # Retry even if we only need to release a finished worker's slot.
        try:
            previous = history.read_json(path) if path.exists() else {}
            runs = {key: counts for key, counts in previous.items()
                    if key == batch.name or _alive(key)}
            # Atomic JSON replacement preserves insertion order. Only the oldest
            # batch with waiters can admit work, even if several slots just freed.
            runs[batch.name] = [active, waiting]
            first = next((key for key, (_, pending) in runs.items() if pending), None)
            admitted = 0
            if first == batch.name:
                free = _capacity(route, limit) - sum(used for used, _ in runs.values())
                admitted = min(waiting, max(0, free))
            if active or waiting:
                runs[batch.name] = [active + admitted, waiting - admitted]
            else:
                del runs[batch.name]
            if runs != previous:
                if runs:
                    config.write_json(path, runs)
                else:
                    path.unlink(missing_ok=True)
            return admitted
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)

    # Use a writable, stable regular file for exclusive locking on Linux and macOS.
    with (root / "lock").open("a") as lock:
        try:
            yield claim
        finally:
            # When contended the next claimant reaps us via the supervisor lock.
            claim(0, 0)
