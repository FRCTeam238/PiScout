"""Statistics and the picklists that use them"""
import json
import os
import threading
import unittest
from unittest import mock

import cherrypy

import metrics
import picklists
import scoutforms
import server
import serverinfo
import store
import upload
from tests.test_import import EVENT, V2, csv, season, v2
from tests.test_offline import InFolder, reply


class WithMatches(InFolder):
    def setUp(self):
        super().setUp()
        self.conn = store.connect("test.db")
        self.addCleanup(self.conn.close)
        store.setup(self.conn, season)

    def load(self, scores, event=EVENT):
        """scores: {team: [points scored in each match]}"""
        lines = [v2(match=i, team=t, scored=s) for t, values in scores.items() for i, s in enumerate(values, 1)]
        imported = scoutforms.read(csv(V2, *lines), season.FORMS, event, 2026)
        for record in imported.records:
            record["event"] = event
        store.save_import(self.conn, season, imported)


class MetricsTest(WithMatches):
    def summary(self, mode, team="", event=EVENT):
        return {r["Team"]: r["TeleScored"] for r in metrics.summary(self.conn, ["TeleScored"], event, team, mode)}

    def test_modes(self):
        self.load({238: [10, 20, 30, 60], 811: [50, 50]})
        self.assertEqual(self.summary("Averages"), {238: 30, 811: 50})
        self.assertEqual(self.summary("Trends"), {238: 6.67, 811: 0})
        self.assertEqual(self.summary("Variance"), {238: 30, 811: 0})

    def test_one_team_gets_the_same_answer_as_the_whole_event(self):
        self.load({238: [10, 20, 30, 60], 9999: [500, 0]})
        for mode in ("Averages", "Trends", "Variance", "NoDefense"):
            self.assertEqual(self.summary(mode, 238)[238], self.summary(mode)[238], mode)

    def test_flagged_matches_are_left_out(self):
        self.load({238: [10, 500]})
        self.conn.execute("UPDATE ScoutRecords SET Flag=1 WHERE Match=2")
        self.assertEqual(self.summary("Averages"), {238: 10})

    def test_across_events_uses_the_latest_matches(self):
        self.load({238: [0] * 6}, "2026old")
        self.load({238: [60] * 3}, EVENT)
        self.conn.execute("UPDATE Events SET EndDate='2026-03-01' WHERE EventCode='2026old'")
        self.conn.execute("UPDATE Events SET EndDate='2026-04-01' WHERE EventCode=?", (EVENT,))
        self.assertEqual(self.summary("Season", event=""), {238: 30})

    def test_event_names_are_never_run_as_sql(self):
        self.load({238: [10]})
        self.assertEqual(self.summary("Averages", event="x' OR '1'='1"), {})

    def test_scores(self):
        rows = [{"Team": 1, "a": 0, "b": 10}, {"Team": 2, "a": 10, "b": 0}, {"Team": 3, "a": 5, "b": 5}]
        self.assertEqual(metrics.scores(rows, {"a": 3, "b": 1}), {1: 25, 2: 75, 3: 50})
        self.assertEqual(metrics.scores(rows, {"a": 3, "b": -1}), {1: 0, 2: 100, 3: 50})
        self.assertEqual(metrics.scores(rows, {"a": 0}), {})
        self.assertEqual(metrics.scores(rows, {"from another season": 1}), {})
        self.assertEqual(metrics.scores([], {"a": 1}), {})

    def test_spread(self):
        found = metrics.spread([{"a": v} for v in (0, 10, 20, 30, 100)], "a")
        self.assertEqual((found["worst"], found["low"], found["median"], found["high"], found["best"], found["recent"]), (0, 10, 20, 30, 100, 50))


class PicklistTest(WithMatches):
    def setUp(self):
        super().setUp()
        self.key = picklists.create(self.conn, EVENT, "First pick")

    def picks(self, status=picklists.PICK):
        return picklists.ranked(self.conn, self.key, status)

    def move(self, team, before=None, status=picklists.PICK):
        picklists.move(self.conn, self.key, team, status, before)

    def test_order(self):
        for team in (1, 2, 3):
            self.move(team)
        self.move(3, before=1)
        self.move(1, before=1)  # where it already is, and "before" can't be found
        self.assertEqual(self.picks(), [3, 2, 1])
        self.move(2, status=picklists.DNP)
        self.assertEqual((self.picks(), self.picks(picklists.DNP)), ([3, 1], [2]))

    def test_note_stays_when_a_team_moves(self):
        picklists.annotate(self.conn, self.key, 238, "  triple O ")
        self.move(238)
        self.move(238, status=picklists.NONE)
        self.assertEqual(picklists.notes(self.conn, self.key), {238: "triple O"})

    def test_people_editing_together(self):
        def add(teams):
            conn = store.connect("test.db")
            for team in teams:
                picklists.move(conn, self.key, team, picklists.PICK)
            conn.close()

        people = [threading.Thread(target=add, args=(range(i, 40, 4),)) for i in range(4)]
        [person.start() for person in people]
        [person.join() for person in people]
        self.assertEqual(sorted(self.picks()), list(range(40)))
        ranks = [row[0] for row in self.conn.execute("SELECT Rank FROM PicklistTeams ORDER BY Rank")]
        self.assertEqual(ranks, list(range(1, 41)))

    def test_import_and_rebuild_leave_lists_alone(self):
        self.move(238)
        self.load({811: [5]})
        store.setup(self.conn, season)
        self.assertEqual(self.picks(), [238])

    def test_pit_copy(self):
        self.move(238)
        picklists.annotate(self.conn, self.key, 238, "triple O")
        pit = store.connect("pit.db")
        self.addCleanup(pit.close)
        store.setup(pit, season)
        picklists.replace(pit, json.loads(json.dumps(picklists.export(self.conn, EVENT))))
        self.assertEqual((picklists.ranked(pit, self.key, picklists.PICK), picklists.notes(pit, self.key)), ([238], {238: "triple O"}))
        picklists.change(self.conn, self.key, Deleted=1)
        picklists.replace(pit, picklists.export(self.conn, EVENT))
        self.assertEqual(picklists.lists(pit, EVENT), [])

    def test_copied_once_until_something_changes(self):
        bundle, sent = picklists.export(self.conn, EVENT), []

        def post(url, **values):
            if url.endswith("picklistExport"):
                return reply(bundle)
            sent.append(values["files"]["file"][1])
            return reply("OK")

        with mock.patch("upload.requests.post", post), mock.patch.object(upload, "_copied", None), mock.patch.object(serverinfo, "SERVER", "http://remote.test"):
            self.assertIn("1 picklist copied", upload.copyPicklists()[0])
            self.assertEqual(upload.copyPicklists(), [])
        self.assertEqual(json.loads(sent[0]), bundle)

    def test_no_connection_or_wifi_login_page(self):
        for answer in ({"side_effect": upload.requests.ConnectionError}, {"return_value": reply("<html>Log in</html>")}):
            with mock.patch("upload.requests.post", **answer), mock.patch.object(upload, "_copied", None), mock.patch.object(serverinfo, "SERVER", "http://remote.test"):
                self.assertEqual(upload.copyPicklists(), [])


class LoginTest(unittest.TestCase):
    """On the remote server, the team password can read and the admin password can edit"""

    def allowed(self, session, local=False, remote="http://example.test"):
        with mock.patch.object(cherrypy, "session", session, create=True), mock.patch.object(server, "localInstance", local), \
                mock.patch.object(serverinfo, "SERVER", remote):
            return server.checkAuth(False), picklists._editable()

    def test_remote_server(self):
        self.assertEqual(self.allowed({}), (False, False))
        self.assertEqual(self.allowed({"auth": serverinfo.AUTH}), (True, False))
        self.assertEqual(self.allowed({"auth": serverinfo.AUTH, "admin": serverinfo.ADMIN}), (True, True))

    def test_pit_laptop_only_edits_when_there_is_no_remote_server(self):
        self.assertEqual(self.allowed({}, local=True), (True, False))
        self.assertEqual(self.allowed({}, local=True, remote=""), (True, True))


class EverySeasonTest(unittest.TestCase):
    def test_weights_use_numbers(self):
        import gamespecific as game

        for field in picklists._weightable():
            self.assertIn(field, {**game.NUMERIC_FIELDS, **game.DISPLAY_FIELDS}, field)


class SampleDataTest(InFolder):
    """devserver.py --sample makes up data from each season's form"""

    def test_every_season(self):
        import devserver
        import seasons

        folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "seasons")
        for name in sorted(os.listdir(folder)):
            if not name.startswith("y"):
                continue
            with self.subTest(name):
                one = seasons.load(name[1:])
                devserver.make_sample(name + ".db", one, name[1:] + "dev")
                conn = store.connect(name + ".db")
                count, flagged, teams = conn.execute("SELECT COUNT(*), SUM(Flag), COUNT(DISTINCT Team) FROM ScoutRecords").fetchone()
                conn.close()
                self.assertEqual((count, flagged, teams), (devserver.MATCHES * 6, 0, devserver.TEAMS))
                devserver.make_results(name + ".db", one, name[1:] + "dev")
                conn = store.connect(name + ".db")
                held = conn.execute("SELECT COUNT(*) FROM ScoutRecords WHERE Flag=2").fetchone()[0]
                conn.close()
                self.assertEqual(held, len(devserver.WRONG) * 3)
