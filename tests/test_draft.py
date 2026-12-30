"""Alliance selection"""
import json
import threading
import unittest
from unittest import mock

import cherrypy

import draft
import picklists
import server
import store
import tba
from draft import ABSENT, DECLINE, PICK, SKIP, Draft, DraftError
from tests.test_import import EVENT
from tests.test_picklists import WithMatches

TEAMS = list(range(1, 31))  # team 1 is ranked first


def captains(d):
    return [a["captain"] for a in d.alliances]


class RulesTest(unittest.TestCase):
    def start(self, *steps, alliances=8, rounds=2, teams=TEAMS):
        return Draft(teams, alliances, rounds, steps)

    def test_number_of_alliances(self):
        # The manual's examples are 7 alliances for 24 teams and 6 for 20
        self.assertEqual([draft.alliance_count(n) for n in (75, 25, 24, 20)], [8, 8, 7, 6])

    def test_order_of_picks(self):
        d, order = self.start(alliances=3, rounds=3), []
        while not d.finished:
            order.append((d.round, d.choosing()[0]))
            d.play(PICK, d.available()[-1], d.choosing()[0])
        self.assertEqual(order, [(1, 1), (1, 2), (1, 3), (2, 3), (2, 2), (2, 1), (3, 1), (3, 2), (3, 3)])

    def test_captains_move_up_when_one_is_picked(self):
        d = self.start([PICK, 2, 1])
        self.assertEqual((captains(d)[:3], d.next_captains()[4]), ([1, 3, None], 3))
        d.play(PICK, 20, 2)  # not a captain, so nobody moves
        self.assertEqual((captains(d)[:3], d.next_captains()[5]), ([1, 3, 4], 4))

    def test_declining(self):
        d = self.start([DECLINE, 3, None])
        self.assertEqual((d.choosing(), 3 in d.available()), ([1], False))
        with self.assertRaises(DraftError):
            d.play(PICK, 3, 1)
        d.play(PICK, 2, 1)
        self.assertEqual(captains(d)[1], 3)  # they can still be a captain, and pick
        d.play(PICK, 4, 2)

    def test_absent_captain(self):
        d = self.start([ABSENT, 1, None])  # called, but not there
        self.assertEqual((captains(d)[0], d.next_captains()[3]), (2, 2))
        d.play(ABSENT, 5)
        self.assertEqual(sorted(d.next_captains()), [3, 4, 6, 7, 8, 9, 10])
        d.play(PICK, 3, 1)
        for team in (2, 3, 5):  # already on an alliance, or already marked
            with self.assertRaises(DraftError):
                d.play(ABSENT, team)

    def test_out_of_time(self):
        d = self.start([SKIP], alliances=3)
        self.assertEqual((d.choosing(), captains(d)), ([2, 1], [1, 2, None]))
        d.play(PICK, 10, 2)
        self.assertEqual(d.choosing(), [3, 1])
        d.play(PICK, 11, 3)
        self.assertEqual((d.choosing(), d.round), ([1], 1))  # the round waits for them
        with self.assertRaises(DraftError):
            d.play(SKIP)
        d.play(PICK, 12, 1)
        self.assertEqual((d.choosing(), d.round), ([3], 2))

    def test_impossible_steps(self):
        for step in ([PICK, 1, 1], [PICK, 99, 1], [PICK, 5, 2], ["other", 5, 1]):
            with self.subTest(step), self.assertRaises(DraftError):
                self.start(step)

    def test_finishes(self):
        d = self.start(alliances=2, rounds=1, teams=[1, 2, 3, 4])
        d.play(PICK, 3, 1)
        d.play(PICK, 4, 2)
        self.assertTrue(d.finished)
        with self.assertRaises(DraftError):
            d.play(PICK, 5, 1)

    def test_about_us(self):
        d = self.start()
        self.assertEqual(d.about(1), "We're on alliance 1, and it's our pick now.")
        self.assertEqual(d.about(3), "We'll be captain of alliance 3 unless someone picks us first, picking after 2 more.")
        self.assertEqual(d.about(9), "We'll move up to captain if 1 more team ranked above us is picked.")
        self.assertEqual(d.about(30), "We're waiting to be picked.")
        self.assertEqual(d.about(238), "")
        d.play(PICK, 20, 1)
        self.assertEqual(d.about(20), "We're on alliance 1, picking after 14 more.")


class SharedDraftTest(WithMatches):
    def setUp(self):
        super().setUp()
        self.load({238: [50, 60], 811: [40, 40], 1519: [30, 30], 4: [10, 10]})
        self.key = picklists.create(self.conn, EVENT, "First pick")
        picklists.move(self.conn, self.key, 1519, picklists.PICK)
        self.admin = True
        for patch in (
            mock.patch.object(server, "datapath", "test.db"), mock.patch.object(cherrypy, "session", {"event": EVENT, "mode": "Averages"}, create=True),
            mock.patch.object(server, "checkAuth", lambda admin: self.admin or not admin), mock.patch.object(tba, "online", False), mock.patch.object(tba, "_fetch"),
            mock.patch.object(cherrypy.request, "method", "POST"),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.site = server.ScoutServer()

    def begin(self, teams="811 238 1519 4", **values):
        return json.loads(self.site.draftStart(EVENT, teams, values.get("alliances", "2"), "1", values.get("keep", "")))

    def step(self, seen, what, team="", alliance=""):
        return json.loads(self.site.draftStep(EVENT, str(seen), what, str(team), str(alliance)))

    def test_following_along(self):
        self.assertIn("follow along once", str(self.site.draft()))
        before = self.begin()
        self.assertEqual((before["problem"], before["state"]["choosing"], before["state"]["us"][:30]), ("", [1], "We'll be captain of alliance 2"))
        self.assertNotIn("state", json.loads(self.site.draftState(EVENT, before["draft"], before["lists"])))
        self.step(0, PICK, 238, 1)
        after = json.loads(self.site.draftState(EVENT, before["draft"], before["lists"]))
        self.assertEqual((after["state"]["alliances"][0]["picks"], after["state"]["available"]), ([238], [4]))
        self.assertIn("data-team=\"1519\"", str(self.site.draft()))

    def test_same_pick_entered_twice_counts_once(self):
        self.begin()
        replies = []

        def enter(team):
            conn = store.connect("test.db")
            try:
                draft.change(conn, EVENT, 0, lambda steps: steps + [[PICK, team, 1]])
            except DraftError as e:
                replies.append(str(e))
            conn.close()

        people = [threading.Thread(target=enter, args=(team,)) for team in (238, 238, 1519, 4)]
        [p.start() for p in people]
        [p.join() for p in people]
        self.assertEqual((len(replies), len(draft.load(self.conn, EVENT)["Steps"])), (3, 1))

    def test_impossible_step_changes_nothing(self):
        self.begin()
        self.assertIn("isn't alliance 2's turn", self.step(0, PICK, 238, 2)["problem"])
        self.assertEqual(draft.load(self.conn, EVENT)["Steps"], [])

    def test_undo(self):
        self.begin()
        self.step(0, DECLINE, 238)
        self.assertEqual(json.loads(self.site.draftUndo(EVENT, "1"))["state"]["declined"], [])
        self.assertEqual(json.loads(self.site.draftUndo(EVENT, "0"))["problem"], "")  # nothing left to undo

    def test_correcting_the_ranking_keeps_the_picks(self):
        self.begin()
        self.step(0, PICK, 1519, 1)
        self.assertEqual(self.begin("238 811 1519 4", keep="yes")["state"]["alliances"][0], {"number": 1, "captain": 238, "picks": [1519]})
        self.assertIn("doesn't fit", self.begin("1519 811 238 4", keep="yes")["problem"])
        self.assertIn("twice", self.begin("811 811 238 4")["problem"])
        self.assertEqual(self.begin()["state"]["count"], 0)

    def test_who_can_enter_picks(self):
        self.begin()
        self.admin = False
        self.assertIn("Alliance selection", str(self.site.draft()))
        for change in (lambda: self.begin(), lambda: self.step(0, PICK, 238, 1), lambda: self.site.draftUndo(EVENT, "0")):
            with self.assertRaises(cherrypy.HTTPError):
                change()

    def test_ranking(self):
        tba._save("event/%s/rankings" % EVENT, {"rankings": [{"rank": 2, "team_key": "frc238"}, {"rank": 1, "team_key": "frc811"}]})
        self.assertEqual(draft.ranking(EVENT, {4, 238}), ([811, 238, 4], 0))
