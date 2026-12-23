import logging
import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from haze_release import Follower, Report, Result, Status, Update, whats_new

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


    def test_a_done_update_says_what_it_brought(self):
        follower = self.follower()
        follower.start("site-2.4", news=["Search finds typos", "Dark mode"])
        self.assertEqual([update.news for update in follower.running()], [("Search finds typos", "Dark mode")])
        self.state["site-2.4"] = Status.DONE
        follower.check()
        self.assertEqual(self.told[0].news, ("Search finds typos", "Dark mode"))
        self.assertEqual(follower.history()[0].news, ("Search finds typos", "Dark mode"))
        self.assertEqual(follower.running(), [])

    def test_an_update_that_did_not_end_well_brought_nothing(self):
        for status in (Status.FAILED, Status.ROLLED_BACK, Status.TIMED_OUT, Status.UNKNOWN):
            for answer in (status, Report(status, news=("Dark mode",))):
                with self.subTest(answer=answer):
                    self.told.clear()
                    self.store = self.folder / f"{status}-{type(answer).__name__}.db"
                    follower = self.follower()
                    follower.start("site-2.4", news=["Dark mode"])
                    self.state["site-2.4"] = answer
                    follower.check()
                    self.assertEqual([(r.status, r.news) for r in self.told], [(status, ())])
                    self.assertEqual(follower.history()[0].news, ())

    def test_a_result_made_with_the_plain_text_of_a_status_keeps_its_news(self):
        self.assertEqual(Result("site-2.4", "done", 0.0, 1.0, news=("Dark mode",)).news, ("Dark mode",))
        self.assertEqual(Result("site-2.4", "failed", 0.0, 1.0, news=("Dark mode",)).news, ())

    def test_a_report_carries_its_detail_and_the_news_that_really_came(self):
        follower = self.follower()
        follower.start("site-2.4", news=["Search finds typos", "Dark mode"])
        self.state["site-2.4"] = Report(Status.DONE, detail={"took": 40}, news=("Dark mode",))
        follower.check()
        self.assertEqual((self.told[0].detail, self.told[0].news), ({"took": 40}, ("Dark mode",)))

    def test_the_last_detail_of_a_running_update_comes_with_the_timeout(self):
        follower = self.follower()
        follower.start("site-2.4")
        self.state["site-2.4"] = Report(Status.RUNNING, detail="step 3 of 7")
        self.assertEqual(follower.check(), [])
        self.now += HOUR
        follower.check()
        self.assertEqual((self.told[0].status, self.told[0].detail), (Status.TIMED_OUT, "step 3 of 7"))

    def test_news_that_cannot_be_read_is_asked_for_again_and_holds_up_nobody(self):
        follower = self.follower()
        follower.start("a", news=["Dark mode"])
        follower.start("b")
        self.state["b"] = Status.DONE
        for wrong in (5, "Dark mode", [1]):
            self.state["a"] = Report(Status.DONE, news=wrong)
            follower.check()
        self.assertEqual(self.told_statuses(), [("b", Status.DONE)])
        self.now += HOUR
        follower.check()
        self.assertEqual((self.told[1].status, self.told[1].news), (Status.UNKNOWN, ()))

    def test_one_text_is_not_taken_for_a_list_of_news(self):
        with self.assertRaises(TypeError):
            self.follower().start("site-2.4", news="Dark mode")

    def test_the_caller_can_give_the_time(self):
        follower = self.follower()
        follower.start("site-2.4")
        self.state["site-2.4"] = Status.RUNNING
        self.assertEqual(follower.check(now=self.now + HOUR - 1), [])
        [result] = follower.check(now=self.now + HOUR)
        self.assertEqual((result.status, result.ended_at), (Status.TIMED_OUT, self.now + HOUR))

    def test_a_store_file_of_the_first_version_goes_on_and_the_first_version_can_still_use_it(self):
        db = sqlite3.connect(self.store)
        self.addCleanup(db.close)
        db.execute(
            "CREATE TABLE updates (name TEXT PRIMARY KEY, status TEXT NOT NULL,"
            " started_at REAL NOT NULL, ended_at REAL, notified INTEGER NOT NULL DEFAULT 0)"
        )
        add = "INSERT INTO updates (name, status, started_at) VALUES (?, 'running', ?)"
        db.execute(add, ("old", self.now))
        db.commit()
        follower = self.follower()
        # What 0.1 writes, after the file was opened by this version.
        db.execute(add, ("old-again", self.now))
        db.commit()
        self.state.update({"old": Status.DONE, "old-again": Status.DONE})
        self.assertEqual([(r.name, r.news) for r in follower.check()], [("old", ()), ("old-again", ())])

    def test_an_update_the_first_version_ended_as_failed_brought_nothing(self):
        follower = self.follower()
        follower.start("site-2.4", news=["Dark mode"])
        db = sqlite3.connect(self.store)
        self.addCleanup(db.close)
        # 0.1 does not know the news, so it leaves them in the row.
        db.execute("UPDATE updates SET status = 'failed', ended_at = ?", (self.now,))
        db.commit()
        self.assertEqual([(r.status, r.news) for r in follower.history()], [(Status.FAILED, ())])

    def test_a_program_that_may_only_read_the_file_can_show_the_history(self):
        follower = self.follower()
        follower.start("site-2.4")
        self.state["site-2.4"] = Status.DONE
        follower.check()
        connect = sqlite3.connect
        address = f"{self.store.resolve().as_uri()}?mode=ro"
        with mock.patch("haze_release.sqlite3.connect", lambda path, **more: connect(address, uri=True, **more)):
            self.assertEqual([r.name for r in self.follower().history()], ["site-2.4"])


class OwnStoreTest(unittest.TestCase):
    """A program that keeps its updates in its own database."""

    class Rows:
        """Records the end and sends the message together: when sending fails, neither has happened."""

        def __init__(self):
            self.open = {"site-2.4": Update("site-2.4", 0.0, ("Dark mode",))}

        def running(self):
            return self.open.values()

        def finish(self, result, notify):
            if result.name not in self.open:
                return None
            notify(result)
            del self.open[result.name]
            return replace(result, notified=True)

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def test_a_message_that_fails_is_sent_by_the_next_check(self):
        told = []
        broken = [OSError("database away")]

        def notify(result):
            if broken:
                raise broken.pop()
            told.append(result)

        follower = Follower(self.Rows(), read=lambda name: Status.DONE, notify=notify, timeout=HOUR)
        with self.assertRaises(OSError):
            follower.check(now=1.0)
        self.assertEqual([update.name for update in follower.running()], ["site-2.4"])
        follower.check(now=2.0)
        follower.check(now=3.0)
        self.assertEqual([(r.name, r.news, r.ended_at) for r in told], [("site-2.4", ("Dark mode",), 2.0)])

    def test_an_update_that_cannot_be_recorded_does_not_hold_up_the_others(self):
        rows = self.Rows()
        rows.open["site-2.5"] = Update("site-2.5", 0.0)
        told = []

        def notify(result):
            if result.name == "site-2.4":
                raise OSError("database away")
            told.append(result.name)

        follower = Follower(rows, read=lambda name: Status.DONE, notify=notify, timeout=HOUR)
        with self.assertRaises(OSError):
            follower.check()
        self.assertEqual((told, list(rows.open)), (["site-2.5"], ["site-2.4"]))

    def test_an_end_the_store_had_already_is_not_returned(self):
        rows = self.Rows()

        def read(name):
            rows.open = {}
            return Status.DONE

        told = []
        self.assertEqual(Follower(rows, read=read, notify=told.append, timeout=HOUR).check(), [])
        self.assertEqual(told, [])

    def test_starting_and_the_history_are_its_own(self):
        follower = Follower(self.Rows(), read=lambda name: Status.DONE, notify=print, timeout=HOUR)
        with self.assertRaises(TypeError):
            follower.start("site-2.5")
        with self.assertRaises(TypeError):
            follower.history()


class WhatsNewTest(unittest.TestCase):
    NOTES = {"2.9.0": ["a"], "2.10.0": ["b"], "2.10.1": ["c"], "3.0.0": ["d"]}

    def test_the_notes_between_two_versions_newest_first(self):
        self.assertEqual(list(whats_new(self.NOTES, "2.9.0", "2.10.1").items()), [("2.10.1", ["c"]), ("2.10.0", ["b"])])

    def test_an_old_version_without_notes_still_marks_the_place(self):
        self.assertEqual(list(whats_new(self.NOTES, "2.9.5", "3.0.0")), ["3.0.0", "2.10.1", "2.10.0"])

    def test_going_back_or_staying_brings_nothing(self):
        self.assertEqual(whats_new(self.NOTES, "3.0.0", "2.9.0"), {})
        self.assertEqual(whats_new(self.NOTES, "3.0.0", "3.0.0"), {})

    def test_when_the_old_version_is_not_known_only_the_new_one_is_named(self):
        self.assertEqual(whats_new(self.NOTES, None, "2.10.0"), {"2.10.0": ["b"]})
        self.assertEqual(whats_new(self.NOTES, None, "9.0"), {})

    def test_versions_are_read_as_people_write_them(self):
        self.assertEqual(list(whats_new({"v2.4": 1, "2.5.0+build7": 2}, "2.4.0", "v2.5")), ["2.5.0+build7"])

    def test_a_version_before_the_release_comes_before_it(self):
        notes = {"2.5.0": 1, "2.5.0-beta.2": 2, "2.5.0-beta.10": 3, "2.5.0-rc": 4}
        self.assertEqual(list(whats_new(notes, "2.4", "2.5")), ["2.5.0", "2.5.0-rc", "2.5.0-beta.10", "2.5.0-beta.2"])
        self.assertEqual(list(whats_new(notes, "2.4", "2.5.0-beta.10")), ["2.5.0-beta.10", "2.5.0-beta.2"])
        self.assertEqual(list(whats_new(notes, "2.5.0-rc", "2.5.0")), ["2.5.0"])

    def test_a_name_that_is_not_a_version_is_refused(self):
        for notes, old, new in (({"soon": 1}, "1.0", "2.0"), ({}, "spring", "2.0"), ({}, "1.0", "")):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                whats_new(notes, old, new)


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
