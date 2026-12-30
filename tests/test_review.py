"""Finding records that don't match the official results"""
from unittest import mock

import cherrypy

import metrics
import review
import server
import store
import tba
from tests.test_import import EVENT, season
from tests.test_picklists import WithMatches

RED, BLUE = (1, 2, 3), (4, 5, 6)
SCORED = 60  # each made-up record is worth this much, with 10 from fuel in auto


def played(number, red=180, blue=180, climbs=("None",) * 3, teams=(RED, BLUE)):
    def breakdown(score):
        robots = {"endGameTowerRobot%d" % i: climb for i, climb in enumerate(climbs, 1)}
        return {"totalPoints": score + 15, "foulPoints": 15, **robots}

    return {
        "comp_level": "qm", "match_number": number,
        "alliances": {c: {"score": s + 15, "team_keys": ["frc%d" % t for t in ts]} for c, s, ts in (("red", red, teams[0]), ("blue", blue, teams[1]))},
        "score_breakdown": {"red": breakdown(red), "blue": breakdown(blue)},
    }


class PlayedEvent(WithMatches):
    def setUp(self):
        super().setUp()
        self.matches = 5
        self.load({team: [50] * self.matches for team in RED + BLUE})

    def publish(self, *results):
        tba._save("event/%s/matches" % EVENT, list(results) + [played(n) for n in range(len(results) + 1, self.matches + 1)])
        with self.conn:
            return review.refresh(self.conn, EVENT)

    def flags(self, match=1):
        return {r["Team"]: r["Flag"] for r in self.conn.execute("SELECT Team, Flag FROM ScoutRecords WHERE Match=? ORDER BY Team", (match,))}

    def key(self, team, match=1):
        return self.conn.execute("SELECT RecordKey FROM ScoutRecords WHERE Team=? AND Match=?", (team, match)).fetchone()[0]

    def correct(self, team, **changes):
        store.correct(self.conn, season, self.key(team), changes)


class ReviewTest(PlayedEvent):
    def test_nothing_is_held_without_results(self):
        with self.conn:
            found = review.refresh(self.conn, EVENT)
        self.assertEqual((found.official, found.scores(), found.missing(), set(self.flags().values())), (0, [], [], {0}))

    def test_far_off_alliance_is_left_out_of_the_statistics(self):
        found = self.publish(played(1, red=90))
        self.assertEqual(self.flags(), {1: 2, 2: 2, 3: 2, 4: 0, 5: 0, 6: 0})
        self.assertEqual([(r["match"], r["color"], r["official"], r["scouted"]) for r in found.scores()], [(1, "red", 90, 180)])
        self.assertEqual({r["Team"]: r["Matches"] for r in self.counted()}, {1: 4, 2: 4, 3: 4, 4: 5, 5: 5, 6: 5})

    def counted(self):
        return [{"Team": team, "Matches": len(rows)} for team, rows in metrics.records(self.conn, EVENT).items()]

    def test_small_and_low_scoring_differences_are_fine(self):
        self.publish(played(1, red=115, blue=250))
        self.assertEqual(set(self.flags().values()), {0})
        rows = [{"match": i, "official": o, "scouted": s, "difference": s - o} for i, (o, s) in enumerate([(200, 200), (200, 210), (10, 40)])]
        self.assertEqual(review.far_off(rows), [])

    def test_correcting_the_record_brings_the_alliance_back(self):
        self.publish(played(1, red=130))  # 180 is close enough
        self.correct(2, TeleScored=300)
        self.assertEqual(self.flags()[1], 2)
        self.correct(2, TeleScored=0)
        self.assertEqual(set(self.flags().values()), {0})

    def test_a_persons_choice_is_kept(self):
        self.publish(played(1, red=90))
        self.correct(2, Flag=1)  # one bad record explains it, so the others count again
        self.assertEqual(self.flags(), {1: 0, 2: 1, 3: 0, 4: 0, 5: 0, 6: 0})
        self.correct(2, Flag=0)  # they were right about this one, but nobody has checked the other two
        self.assertEqual(self.flags(), {1: 2, 2: 0, 3: 2, 4: 0, 5: 0, 6: 0})
        self.correct(1, Flag=0)
        self.correct(3, Flag=0)
        found = self.publish(played(1, red=90))
        self.assertEqual((found.scores(), set(self.flags().values())), ([], {0}))

    def test_new_results_change_it(self):
        self.publish(played(1, red=90))
        self.publish(played(1, red=180))
        self.assertEqual(set(self.flags().values()), {0})

    def test_loading_the_file_again_keeps_it(self):
        self.publish(played(1, red=90))
        self.load({team: [50] * self.matches for team in RED + BLUE})
        self.assertEqual(self.flags()[1], 2)

    def test_nothing_is_left_out_when_many_are_wrong(self):
        found = self.publish(played(1, red=60, blue=60), played(2, red=60, blue=60))
        self.assertTrue(found.unreliable)
        self.assertEqual((len(found.scores()), set(self.flags().values())), (4, {0}))

    def test_most_unusual_robot(self):
        self.correct(3, TeleScored=250)
        row = self.publish(played(1)).scores()[0]
        self.assertEqual((row["unusual"], [(t["team"], t["usual"]) for t in row["teams"]]), (3, [(1, SCORED), (2, SCORED), (3, SCORED)]))

    def test_accuracy_still_includes_what_was_left_out(self):
        found = self.publish(played(1, red=90))
        rows, _ = review.compare(found.matches, review.scouted_points(self.conn, EVENT))
        self.assertEqual(len(rows), 2 * self.matches)

    def test_wrong_team_and_missing_robots(self):
        found = self.publish(played(1, teams=(RED, (4, 5, 7))))
        self.assertEqual(self.flags()[6], 1)
        self.assertEqual([(r["team"], r["match"], r["missing"]) for r in found.wrong_teams()], [(6, 1, [7])])
        self.assertEqual(found.missing(), [(1, [7])])
        self.correct(6, Team=7)
        self.assertEqual(self.flags()[7], 0)

    def test_climbs(self):
        found = self.publish(played(1, climbs=("Level3", "None", "None")))
        self.assertEqual({(r["team"], r["question"], r["scouted"], r["official"]) for r in found.disagreements(season)},
                         {(1, "Climb level", "NoAttempt", "L3"), (4, "Climb level", "NoAttempt", "L3")})
        self.correct(1, ClimbLevel="L3")
        self.correct(4, Flag=0)
        self.assertEqual(review.refresh(self.conn, EVENT).disagreements(season), [])
        self.assertEqual(found.disagreements(object()), [])  # a season doesn't need to check anything


class ReviewPagesTest(PlayedEvent):
    """The same event, through the website"""

    def setUp(self):
        super().setUp()
        self.publish(played(1, red=90, climbs=("Level3", "None", "None")))
        for patch in (
            mock.patch.object(server, "datapath", "test.db"), mock.patch.object(cherrypy, "session", {"event": EVENT, "mode": "Averages"}, create=True),
            mock.patch.object(server, "checkAuth", lambda admin: self.allowed), mock.patch.object(tba, "online", False), mock.patch.object(tba, "_fetch"),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.allowed = True
        self.site = server.ScoutServer()

    def test_page(self):
        page = str(self.site.review())
        for text in ("Match 1, red", "Climb level", "Different from the referees"):
            self.assertIn(text, page)

    def test_edit_page_says_why(self):
        self.assertIn("official score without fouls was 90", str(self.site.edit(key=self.key(1))))

    def test_saving_the_edit_page_does_not_change_the_reason(self):
        self.site.edit(key=self.key(1), Flag="1", TeleScored="50")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM Corrections").fetchone()[0], 0)
        self.site.edit(key=self.key(1), Flag="0")
        self.assertEqual(self.flags()[1], 0)

    def test_confirm(self):
        keys = [self.key(t) for t in RED]
        with mock.patch.object(cherrypy.request, "method", "GET"), self.assertRaises(cherrypy.HTTPError):
            self.site.confirm(keys)
        with mock.patch.object(cherrypy.request, "method", "POST"):
            self.allowed = False
            with self.assertRaises(cherrypy.HTTPError):
                self.site.confirm(keys)
            self.allowed = True
            self.site.confirm(keys)
        self.assertEqual(set(self.flags().values()), {0})

