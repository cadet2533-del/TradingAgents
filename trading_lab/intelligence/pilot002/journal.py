"""Durable single-owner checkpoint. Public exports never contain raw bodies."""
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile

from . import plan


class Blocked(RuntimeError):
    """A mandatory control is unavailable or has failed."""


def encode(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode()


def digest(body):
    return hashlib.sha256(body).hexdigest()


def atomic(path, data):
    fd, pending = tempfile.mkstemp(dir=path.parent, prefix=".pending-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, path)
        fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if os.path.exists(pending):
            os.unlink(pending)


class Journal:
    def __init__(self, path, run_id, protocol_hash, approval_hash, clock, create=False):
        self.path = Path(path)
        self.clock = clock
        self.identity = [run_id, protocol_hash, approval_hash, plan.PLAN_HASH]
        if create:
            # The directory itself is a permanent one-shot marker, including a failed genesis.
            self.path.mkdir(mode=0o700, exist_ok=False)
            fd = os.open(self.path.parent, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        self.file = self.path / "state.json"
        self.lock = (self.path / "lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if create:
                self.initialize()
            self.state = self.read()
            self.now()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.lock.close()
            raise Blocked("journal missing, inconsistent, or already locked") from exc
        except BaseException:
            self.lock.close()
            raise

    def initialize(self):
        wall, mono, boot = self.clock()
        self.state = {
            "identity": self.identity, "start": wall, "network_from": wall + 5 * plan.MIN,
            "network_until": wall + 25 * plan.MIN, "analysis_until": wall + 35 * plan.MIN,
            "until": wall + 45 * plan.MIN, "anchor": [wall, mono, boot],
            "t": None, "attempts": [], "halt": None, "cohort": None, "preflight": None,
            "docs": None, "status": "RUNNING",
            "rows": {key: {"status": "not_attempted", "reason": "pending"} for key in plan.BY_KEY},
        }
        self.save()

    def read(self):
        envelope = json.loads(self.file.read_bytes())
        state = envelope["state"]
        if envelope["sha256"] != digest(encode(state)) or state["identity"] != self.identity:
            raise Blocked("checkpoint hash or frozen identity mismatch")
        if set(state["rows"]) != set(plan.BY_KEY):
            raise Blocked("checkpoint inventory mismatch")
        return state

    def now(self):
        wall, mono, boot = self.clock()
        start_wall, start_mono, original_boot = self.state["anchor"]
        # A reboot/unverifiable clock requires a verified checkpoint procedure, never a new S.
        if boot != original_boot or mono < start_mono or abs(wall - start_wall - (mono - start_mono)) > 250:
            raise Blocked("clock continuity unverified")
        if self.state["attempts"] and wall < self.state["attempts"][-1]["sent"]:
            raise Blocked("clock before last reservation")
        return wall

    def save(self):
        payload = encode(self.state)
        if len(payload) > 1024**2:
            raise Blocked("journal limit")
        atomic(self.file, encode({"state": self.state, "sha256": digest(payload)}))

    def stop(self, reason):
        self.state["halt"] = self.state["halt"] or reason
        self.state["status"] = "BLOCKED"
        self.save()

    def public(self):
        data = copy.deepcopy(self.state)
        data.pop("anchor")
        data["cohort_size"] = len(data.pop("cohort") or [])
        for item in data["attempts"]:
            item.pop("query", None)
        return data

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.lock.close()
