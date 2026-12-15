"""Post identifiers: ULID, monotonic within a process.

C23 needs ``(receivedAt, id)`` to be a *total* order that pagination can walk
without losing or repeating a row, and ``receivedAt`` has second precision. So
within one second the tie-break has to be stable, and making it agree with
arrival order is free: a monotonic ULID's random half is incremented rather
than redrawn when the millisecond did not advance.

The alphabet is Crockford base32, which is inside the id charset
``^[A-Za-z0-9_-]{1,64}$`` the schema names, and the 26 characters are
lexicographically ordered by the instant they encode.

The order this module guarantees is **within one process**, and that is the whole
claim: the state below is a module global, so a deployment that ran several
workers (``--workers``, prefork) would mint from an independent random timeline in
each, and a row inserted by one worker could carry an id below one a reader had
already passed — a keyset walk would then skip it forever. The panel starts a
single worker, which is what this is written for; a multi-worker deployment would
need a shared sequence, not this module.
"""

from __future__ import annotations

import os
import secrets
import threading
import time

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

#: 48-bit timestamp + 80-bit randomness, both base32 encoded.
_TIME_CHARS = 10
_RANDOM_CHARS = 16
_RANDOM_BITS = 80
_RANDOM_MASK = (1 << _RANDOM_BITS) - 1

_lock = threading.Lock()
#: ``pid`` is part of the state so a forked child reseeds instead of continuing the
#: parent's run: children that inherited one ``(ms, rand)`` pair and kept stepping
#: it in lockstep would mint the same ids in every worker.
_last: dict[str, int] = {"ms": -1, "rand": 0, "pid": -1}


def _encode(value: int, chars: int) -> str:
    digits = []
    for _ in range(chars):
        digits.append(_ALPHABET[value & 0x1F])
        value >>= 5
    return "".join(reversed(digits))


def new_post_id() -> str:
    """A fresh post id: time-ordered, unique, and greater than the last one."""
    with _lock:
        pid = os.getpid()
        if _last["pid"] != pid:
            _last["pid"] = pid
            _last["ms"] = -1
            _last["rand"] = 0
        # Clamped, not taken as given: a clock that steps backwards (an NTP
        # correction, a container restored from a snapshot) must not mint an id
        # below one already issued. Pagination walks ``(received_at, id)``, so an
        # id out of order is a row that can be skipped and never seen again.
        moment = max(int(time.time() * 1000), _last["ms"])
        if moment == _last["ms"]:
            # Same millisecond: step the randomness so ordering still agrees
            # with arrival. Wrapping (2**80 in one millisecond) is not a case
            # that can happen, but masking keeps the id well-formed if it did.
            _last["rand"] = (_last["rand"] + 1) & _RANDOM_MASK
        else:
            _last["ms"] = moment
            _last["rand"] = secrets.randbits(_RANDOM_BITS)
        moment, randomness = _last["ms"], _last["rand"]
    return _encode(moment & ((1 << 48) - 1), _TIME_CHARS) + _encode(randomness, _RANDOM_CHARS)
