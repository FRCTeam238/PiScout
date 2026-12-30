"""The pit laptop: no internet, files from a flash drive, and uploads when there is a connection. Nothing here uses the network."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests

import piscout
import scoutforms
import seasons
import serverinfo
import store
import tba
import upload
from tests.test_import import EVENT, V2, csv, v2

season = seasons.load(EVENT)


def reply(text, status=200):
    answer = requests.Response()
    answer.status_code = status
    answer._content = (text if isinstance(text, str) else json.dumps(text)).encode()
    return answer


class InFolder(unittest.TestCase):
    """Runs each test in its own empty folder"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(folder.name)
        tba.online = None
        tba._tried.clear()


class BlueAllianceTest(InFolder):
    def test_saved_answer_is_used_offline(self):
        with mock.patch("tba.requests.get", return_value=reply([{"team_number": 238}])):
            self.assertEqual(tba.teams(EVENT), {238})
        tba._tried.clear()
        with mock.patch("tba.requests.get", side_effect=requests.ConnectionError):
            self.assertEqual(tba.teams(EVENT), {238})
            self.assertEqual(tba.matches(EVENT), [])  # never saved
        self.assertFalse(tba.online)

    def test_nothing_published_keeps_what_is_saved(self):
        tba.save_schedule(EVENT, {1: {1: "R1", 2: "R2", 3: "R3", 4: "B1", 5: "B2", 6: "B3"}})
        with mock.patch("tba.requests.get", return_value=reply([])):
            self.assertEqual(tba.schedule(EVENT)[1][4], "B1")

    def test_wifi_login_page_is_not_an_answer(self):
        with mock.patch("tba.requests.get", return_value=reply("<html>Log in</html>")):
            self.assertIsNone(tba.details(EVENT))
        self.assertFalse(tba.online)

    def test_pages_wait_for_a_dead_connection_only_once(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def hang(*args, **kwargs):
            release.wait(10)
            raise requests.ConnectTimeout

        with mock.patch("tba.requests.get", side_effect=hang), mock.patch("tba.WAIT", 0.2):
            start = time.monotonic()
            for n in range(20):
                tba.photo(n, 2026)
            self.assertLess(time.monotonic() - start, 2)


class UploadTest(InFolder):
    def setUp(self):
        super().setUp()
        self.conn = store.connect(":memory:")
        self.addCleanup(self.conn.close)
        store.setup(self.conn, season)
        self.load(v2())
        self.remote = None  # what the remote server answers with, or an error
        self.sent = []
        patches = (mock.patch("upload.requests.post", self.post), mock.patch.object(serverinfo, "SERVER", "http://remote.test"))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def load(self, *rows):
        store.save_import(self.conn, season, scoutforms.read(csv(V2, *rows), season.FORMS, EVENT, 2026))

    def post(self, url, files=None, **kwargs):
        if url.endswith("/export"):
            return reply([store.export(self.conn, EVENT)])
        self.assertTrue(url.startswith("http://remote.test/"))
        if isinstance(self.remote, Exception):
            raise self.remote
        bundle = json.loads(files["file"][1])
        self.sent.append(bundle)
        return reply("%d records uploaded" % len(bundle["records"])) if self.remote is None else self.remote

    def test_sent_once_until_something_changes(self):
        self.assertIn("1 records uploaded", upload.upload()[0])
        self.load(v2())  # the same file again
        self.assertEqual(upload.upload(), [])
        store.correct(self.conn, season, self.conn.execute("SELECT RecordKey FROM Records").fetchone()[0], {"TeleScored": 5})
        self.assertIn("1 records uploaded", upload.upload()[0])
        self.assertEqual(self.sent[-1]["corrections"][0]["Value"], 5)

    def test_kept_until_there_is_a_connection(self):
        self.remote = requests.ConnectionError()
        self.assertIn("no connection", upload.upload()[0])
        self.remote = None
        self.assertIn("uploaded", upload.upload()[0])

    def test_problems_are_not_counted_as_sent(self):
        for answer, words in ((reply("<html>Log in</html>"), "Wi-Fi"), (reply("", 401), "password"), (reply("", 404), "older version"), (reply("Wrong year", 400), "Wrong year")):
            self.remote = answer
            self.assertIn(words, upload.upload()[0])
        self.remote = None
        self.assertIn("uploaded", upload.upload()[0])

    def test_no_remote_server(self):
        with mock.patch.object(serverinfo, "SERVER", ""):
            self.assertEqual(upload.upload(), [])
        self.assertEqual(self.sent, [])


class FlashDriveTest(InFolder):
    def test_newer_copy_with_the_same_name_is_noticed(self):
        os.mkdir("Sheets")
        for name in ("match.csv", ".~lock.match.csv#", "notes.txt"):
            with open(os.path.join("Sheets", name), "w") as file:
                file.write("a")
        before = piscout.csvFiles()
        self.assertEqual(list(before), ["match.csv"])
        with open("Sheets/match.csv", "w") as file:
            file.write("ab")
        self.assertNotEqual(piscout.csvFiles(), before)
        self.assertEqual(piscout.read("match.csv"), b"ab")


class NoScheduleTest(unittest.TestCase):
    def setUp(self):
        self.conn = store.connect(":memory:")
        self.addCleanup(self.conn.close)
        store.setup(self.conn, season)

    def load(self, *rows):
        imported = scoutforms.read(csv(V2, *rows), season.FORMS, EVENT, 2026)
        return "\n".join(store.save_import(self.conn, season, imported, {EVENT: {}}, {EVENT: {238, 1350}}))

    def test_team_that_is_not_at_the_event(self):
        self.assertIn("line 3: flagged, team 283 isn't at this event", self.load(v2(), v2(team=283, robot="R2")))
        self.assertEqual([r["Team"] for r in self.conn.execute("SELECT Team FROM ScoutRecords WHERE Flag=1")], [283])

    def test_team_added_to_the_event_late_is_kept(self):
        report = self.load(*(v2(match=n, team=58) for n in range(1, 5)))
        self.assertIn("team 58 isn't on the saved team list, but has 4 matches", report)
        self.assertEqual(self.conn.execute("SELECT SUM(Flag) FROM ScoutRecords").fetchone()[0], 0)

    def test_two_teams_in_one_position(self):
        self.assertIn("CHECK match 1 R1. This line has team 1350 and line 2 has team 238", self.load(v2(), v2(team=1350)))

    def test_fewer_records_than_before(self):
        self.load(v2(), v2(match=2))
        self.assertIn("fewer than before", self.load(v2()))

    def test_typed_schedule(self):
        heading = "Match,Red 1,Red 2,Red 3,Blue 1,Blue 2,Blue 3"
        self.assertEqual(scoutforms.read_schedule(csv(heading, "1,1,2,3,4,5,6", ",,,,,,"))[1], {1: "R1", 2: "R2", 3: "R3", 4: "B1", 5: "B2", 6: "B3"})
        self.assertIsNone(scoutforms.read_schedule(csv(V2, v2())))
        with self.assertRaisesRegex(scoutforms.FormError, "Line 2"):
            scoutforms.read_schedule(csv(heading, "1,1,2,3,4,5,5"))


if __name__ == "__main__":
    unittest.main()
