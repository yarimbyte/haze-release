import logging
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from haze_release import Follower, Result, Status

HOUR = 3600


class FollowerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.store = self.folder / "releases.db"
        self.state = {}
        self.told = []
        self.now = 1_000_000.0
        # The tests move the time themselves, so none of them has to wait.
        clock = mock.patch("haze_release.time.time", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        # Failures are part of these tests; their log lines would only hide a real one.
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def follower(self, **changes):
        settings = {"read": self.read, "notify": self.told.append, "timeout": HOUR}
        return Follower(self.store, **{**settings, **changes})

    def read(self, name):
        state = self.state[name]
        if isinstance(state, Exception):
            raise state
        return state

    def told_statuses(self):
        return [(result.name, result.status) for result in self.told]

    def test_a_running_update_is_not_reported(self):
        follower = self.follower()
        follower.start("site-2.4")
        self.state["site-2.4"] = Status.RUNNING
        self.assertEqual(follower.check(), [])
        self.assertEqual(self.told, [])
        self.assertEqual(follower.history(), [])

    def test_every_end_that_read_names_is_reported_as_it_is(self):
        for status in (Status.DONE, Status.FAILED, Status.ROLLED_BACK, Status.TIMED_OUT, Status.UNKNOWN):
            with self.subTest(status=status):
                self.told.clear()
                follower = self.follower()
                follower.start(status.value)
                self.state[status.value] = status
                follower.check()
                self.assertEqual(self.told_statuses(), [(status.value, status)])

    def test_the_result_carries_its_times_and_that_it_was_sent(self):
        follower = self.follower()
        follower.start("site-2.4")
        self.now += 60
        self.state["site-2.4"] = Status.DONE
        expected = Result("site-2.4", Status.DONE, self.now - 60, self.now, notified=True)
        self.assertEqual(follower.check(), [expected])
        self.assertEqual(follower.history(), [expected])

    def test_an_end_is_reported_once_also_after_a_restart(self):
        self.state["site-2.4"] = Status.DONE
        first = self.follower()
        first.start("site-2.4")
        first.check()
        first.check()
        again = self.follower()
        self.assertFalse(again.start("site-2.4"))
        self.assertEqual(again.check(), [])
        self.assertEqual(len(self.told), 1)

    def test_a_restart_keeps_following_and_keeps_the_start_time(self):
        self.state["site-2.4"] = Status.RUNNING
        self.assertTrue(self.follower().start("site-2.4"))
        self.now += HOUR
        again = self.follower()
        self.assertFalse(again.start("site-2.4"))
        again.check()
        self.assertEqual(self.told_statuses(), [("site-2.4", Status.TIMED_OUT)])

    def test_the_timeout_ends_a_running_update_and_not_a_second_earlier(self):
        follower = self.follower()
        follower.start("site-2.4")
        self.state["site-2.4"] = Status.RUNNING
        self.now += HOUR - 1
        self.assertEqual(follower.check(), [])
        self.now += 1
        self.assertEqual([result.status for result in follower.check()], [Status.TIMED_OUT])

    def test_an_end_read_after_the_timeout_still_counts(self):
        follower = self.follower()
        follower.start("site-2.4")
        self.now += 2 * HOUR
        self.state["site-2.4"] = Status.DONE
        follower.check()
        self.assertEqual(self.told_statuses(), [("site-2.4", Status.DONE)])

    def test_a_failed_reading_is_tried_again(self):
        follower = self.follower()
        follower.start("site-2.4")
        # An error, no answer, and a word that is not a Status.
        for unreadable in (OSError("no network"), None, "finished"):
            self.state["site-2.4"] = unreadable
            self.assertEqual(follower.check(), [])
        self.state["site-2.4"] = Status.DONE
        follower.check()
        self.assertEqual(self.told_statuses(), [("site-2.4", Status.DONE)])

    def test_a_state_that_cannot_be_read_until_the_timeout_is_unknown(self):
        follower = self.follower()
        follower.start("site-2.4")
        self.state["site-2.4"] = OSError("no network")
        self.now += HOUR
        follower.check()
        self.assertEqual(self.told_statuses(), [("site-2.4", Status.UNKNOWN)])

    def test_one_unreadable_update_does_not_hold_up_the_others(self):
        follower = self.follower()
        follower.start("a")
        follower.start("b")
        self.state.update(a=OSError("no network"), b=Status.FAILED)
        follower.check()
        self.assertEqual(self.told_statuses(), [("b", Status.FAILED)])

    def test_a_message_that_fails_is_not_sent_again_and_shows_in_the_history(self):
        calls = []

        def notify(result):
            calls.append(result.name)
            if result.name == "a":
                raise OSError("no network")

        follower = self.follower(notify=notify)
        self.state.update(a=Status.DONE, b=Status.DONE)
        follower.start("a")
        follower.start("b")
        self.assertEqual([(r.name, r.notified) for r in follower.check()], [("a", False), ("b", True)])
        follower.check()
        self.assertEqual(calls, ["a", "b"])
        self.assertEqual([(r.name, r.notified) for r in follower.history()], [("a", False), ("b", True)])

    def test_an_end_that_another_follower_took_meanwhile_is_left_to_it(self):
        # The second follower reports the end while the first one is still reading.
        other = self.follower()

        def read(name):
            other.check()
            return Status.DONE

        self.state["site-2.4"] = Status.FAILED
        follower = self.follower(read=read)
        follower.start("site-2.4")
        self.assertEqual(follower.check(), [])
        self.assertEqual(self.told_statuses(), [("site-2.4", Status.FAILED)])

    def test_a_timeout_that_is_not_positive_is_refused(self):
        for timeout in (0, -1, float("nan")):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                self.follower(timeout=timeout)

    def test_the_store_stays_the_same_when_the_working_directory_changes(self):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.folder)
        follower = Follower("here.db", read=self.read, notify=self.told.append, timeout=HOUR)
        follower.start("site-2.4")
        os.chdir(tempfile.gettempdir())
        self.assertFalse(follower.start("site-2.4"))


class ProcessTest(unittest.TestCase):
    """The same promises with real processes on one store."""

    # "die" leaves the process without any cleanup, as a crash or a power cut would.
    SCRIPT = textwrap.dedent(
        """
        import os, sys
        from haze_release import Follower, Status

        store, out, mode = sys.argv[1:]

        def notify(result):
            with open(out, "a", encoding="utf-8") as file:
                file.write(result.name + "\\n")
            if mode == "die":
                os._exit(9)

        follower = Follower(store, read=lambda name: Status.DONE, notify=notify, timeout=60)
        for number in range(1 if mode == "die" else 20):
            follower.start(f"update-{number}")
        follower.check()
        """
    )

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = str(Path(folder.name) / "releases.db")
        self.out = Path(folder.name) / "told.txt"

    def run_script(self, mode):
        return subprocess.Popen([sys.executable, "-c", self.SCRIPT, self.store, str(self.out), mode])

    def test_a_process_that_dies_while_sending_does_not_cause_a_second_message(self):
        self.assertEqual(self.run_script("die").wait(60), 9)
        told = []
        follower = Follower(self.store, read=lambda name: Status.DONE, notify=told.append, timeout=60)
        self.assertEqual(follower.check(), [])
        self.assertEqual(told, [])
        self.assertEqual([(r.name, r.notified) for r in follower.history()], [("update-0", False)])
        self.assertEqual(self.out.read_text(encoding="utf-8"), "update-0\n")

    def test_processes_that_check_at_the_same_time_send_each_message_once(self):
        processes = [self.run_script("live") for _ in range(4)]
        self.assertEqual([process.wait(60) for process in processes], [0] * 4)
        told = self.out.read_text(encoding="utf-8").split()
        self.assertEqual(sorted(told), sorted(f"update-{number}" for number in range(20)))


if __name__ == "__main__":
    unittest.main()
