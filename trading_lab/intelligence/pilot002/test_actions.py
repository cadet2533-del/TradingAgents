"""Exercise checkpoint survival on the same worker and loss of its workspace."""
import os
from pathlib import Path
import shutil
import signal
from tempfile import TemporaryDirectory
import unittest

from . import plan
from .journal import Blocked, Journal
from .runner import Admission, Executor, ReceiptStore, Reply


class WorkerTest(unittest.TestCase):
    def test_sigkill_after_reservation_and_reopen(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp) / "one"
            s = 1_800_000_000_000
            wall = s
            identity = ("synthetic-actions", "a" * 64, "b" * 64)

            def clock():
                return wall, wall - s, "synthetic-boot"

            def wait(until):
                nonlocal wall
                wall = max(wall, until)

            def killed(*_):
                os.kill(os.getpid(), signal.SIGKILL)

            def executor(journal, wire):
                return Executor(journal, ReceiptStore(directory / "raw", plan.DAY),
                                wire, wait, None, lambda *_: 1, 1200)

            child = os.fork()
            if child == 0:
                try:
                    with Journal(directory, *identity, clock, create=True) as journal:
                        pilot = executor(journal, killed)
                        evidence = Admission(*(["synthetic"] * 8))
                        if not pilot.admit(evidence, lambda: True):
                            os._exit(3)
                        wait(journal.state["network_from"])
                        pilot.request(plan.DOC_JOBS[0], {}, journal.state["network_until"])
                    os._exit(2)
                except BaseException:
                    os._exit(1)

            _, status = os.waitpid(child, 0)
            self.assertTrue(os.WIFSIGNALED(status))
            self.assertEqual(os.WTERMSIG(status), signal.SIGKILL)
            wait(s + 5 * plan.MIN)
            with Journal(directory, *identity, clock) as journal:
                self.assertEqual(journal.state["attempts"][0]["status"], "reserved")
                pilot = executor(journal, lambda *_: Reply(200, b"synthetic documentation"))
                pilot.recover()
                pilot.request(plan.DOC_JOBS[0], {}, journal.state["network_until"])
                self.assertEqual([a["status"] for a in journal.state["attempts"]], ["attempt_unknown", 200])
                self.assertEqual(journal.state["start"], s)
                self.assertEqual(journal.state["until"], s + 45 * plan.MIN)
                self.assertEqual(sum(a["retry"] for a in journal.state["attempts"]), 1)

            # Model the next hosted job having a new workspace, with no inherited state.
            shutil.rmtree(directory)
            with self.assertRaises((Blocked, FileNotFoundError)):
                Journal(directory, *identity, clock)
