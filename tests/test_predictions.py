"""Match predictions, and the pages that show them"""
import unittest
from unittest import mock

import cherrypy

import predictions
import seasons
import server
import tba
from tests.test_import import EVENT, season
from tests.test_picklists import WithMatches

FIELDS = server.game.NUMERIC_FIELDS
STRONG, WEAK = (1, 2, 3), (4, 5, 6)
AUTO = 10  # the made-up matches all have this much auto fuel as well


class PredictionsTest(WithMatches):
    def predictor(self, scores=None, event=EVENT):
        if scores:
            self.load(scores)
        return predictions.Predictor(self.conn, season, event, FIELDS)

    def test_nothing_scouted(self):
        predictor = self.predictor()
        match = predictor.match(STRONG, WEAK)
        self.assertFalse(predictor.ready)
        self.assertEqual((match["blue"]["win"], match["red"]["win"], match["blue"]["RP1"]), (0.5, 0.5, 0))

    def test_better_alliance_is_favored(self):
        predictor = self.predictor({**{t: [60, 80, 70, 65] for t in STRONG}, **{t: [40, 60, 70, 50] for t in WEAK}})
        match = predictor.match(STRONG, WEAK)
        self.assertGreater(match["blue"]["win"], 0.6)
        self.assertAlmostEqual(match["blue"]["win"] + match["red"]["win"], 1)
        swapped = predictor.match(WEAK, STRONG)
        self.assertAlmostEqual(swapped["red"]["win"], match["blue"]["win"])
        self.assertAlmostEqual(predictor.match(STRONG, STRONG)["blue"]["win"], 0.5)

    def test_nothing_is_certain(self):
        match = self.predictor({**{t: [300] * 8 for t in STRONG}, **{t: [0] * 8 for t in WEAK}}).match(STRONG, WEAK)
        self.assertEqual((match["blue"]["win"], round(match["red"]["win"], 6)), (0.99, 0.01))

    def test_bonus_chance_depends_on_consistency(self):
        # Both alliances average 90 fuel, and 100 earns the bonus
        predictor = self.predictor({**{t: [20] * 10 for t in STRONG}, **{t: [0, 40] * 5 for t in WEAK}})
        steady, streaky = predictor.alliance(STRONG), predictor.alliance(WEAK)
        self.assertAlmostEqual(steady["score"], streaky["score"])
        self.assertLess(steady["RP1"], 0.2)
        self.assertTrue(0.35 < streaky["RP1"] < 0.65, streaky["RP1"])

    def test_same_answer_every_time_and_in_any_order(self):
        scores = {t: [10, 50, 90] for t in STRONG + WEAK}
        self.assertEqual(self.predictor(scores).alliance((1, 2, 3)), self.predictor().alliance(("3", "1", "2")))

    def test_one_good_match_is_not_a_sure_thing(self):
        few = self.predictor({**{t: [25] for t in STRONG}, **{t: [0] * 6 for t in WEAK}}).alliance(STRONG)["RP1"]
        many = self.predictor({**{t: [25] * 10 for t in STRONG}, **{t: [0] * 6 for t in WEAK}}).alliance(STRONG)["RP1"]
        self.assertLess(few, 0.5)
        self.assertGreater(many, few)

    def test_team_nobody_scouted_counts_as_average(self):
        predictor = self.predictor({1: [10, 10], 2: [20, 20], 3: [60, 60]})
        self.assertAlmostEqual(predictor.alliance((1, 2, 9999))["score"], 10 + 20 + 30 + 3 * AUTO)
        self.assertAlmostEqual(predictor.alliance((1, 2, "254B"))["score"], 10 + 20 + 30 + 3 * AUTO)

    def test_earlier_events_only_count_until_a_team_plays_here(self):
        self.load({1: [90, 90], 2: [30]}, "2026old")
        self.load({1: [10]}, EVENT)
        predictor = self.predictor()
        self.assertEqual([len(predictor.matches(t)) for t in (1, 2, 3)], [1, 1, 0])
        self.assertAlmostEqual(predictor.alliance((1, 2, 2))["score"], 10 + 30 + 30 + 3 * AUTO)

    def test_district_championships_need_more_fuel(self):
        row = {**FIELDS, "TeleScored": 50}
        earned = {code: seasons.load("2026" + code).predict("2026" + code, [row] * 3)["RP1"] for code in ("nhdur", "necmp", "necmp2", "gal")}
        self.assertEqual(earned, {"nhdur": 1, "necmp": 0, "necmp2": 0, "gal": 0})


def match(number, blue, red, score=-1, level="qm"):
    sides = {color: {"team_keys": ["frc%s" % t for t in teams], "score": score} for color, teams in (("blue", blue), ("red", red))}
    return {"match_number": number, "set_number": 1, "comp_level": level, "alliances": sides}


class PredictionPagesTest(WithMatches):
    def setUp(self):
        super().setUp()
        self.load({**{t: [60, 80, 70, 65] for t in STRONG}, **{t: [40, 60, 70, 50] for t in WEAK}})
        self.shown = {}
        for thing in (
            mock.patch.object(cherrypy, "session", {"event": EVENT, "mode": "Trends"}, create=True),
            mock.patch.object(server, "datapath", "test.db"),
            mock.patch.object(server, "sessionCheck"),
            mock.patch.object(server, "render", lambda template, title, **values: self.shown.update(values)),
            mock.patch.object(server.ScoutServer, "database_exists"),
        ):
            thing.start()
            self.addCleanup(thing.stop)

    def test_rankings_add_expected_points_for_matches_still_to_play(self):
        now = [{"team_key": "frc1", "sort_orders": [4, 100], "matches_played": 1}]
        schedule = [match(1, STRONG, WEAK, score=100), match(2, STRONG, WEAK), match(1, STRONG, WEAK, level="sf")]
        with mock.patch.object(tba, "matches", lambda e: schedule), mock.patch.object(tba, "rankings", lambda e: now):
            server.ScoutServer().rankings()
        ranked = dict(self.shown["rankings"])
        expected = server.game.predictor(EVENT).match(STRONG, WEAK)
        self.assertAlmostEqual(ranked["1"]["rp"], 4 + expected["blue"]["points"])  # one match left, and the semifinal has none
        self.assertAlmostEqual(ranked["4"]["rp"], expected["red"]["points"])
        self.assertEqual(ranked["1"]["currentRP"], 4)
        self.assertEqual(self.shown["rankings"][0][0], "1")

    def test_percent(self):
        self.assertEqual([server.percent(c) for c in (0, 0.004, 0.625, 0.996, 1)], ["0%", "0%", "62%", "99%", "99%"])

    def test_pages_agree(self):
        with mock.patch.object(tba, "matches", lambda e: [match(7, STRONG, WEAK)]):
            server.ScoutServer().matches()
        listed = self.shown["matches"][0]["predicted"]
        server.ScoutServer().alliances(*"123456")
        compared = {a["color"]: a for a in self.shown["alliances"]}
        for color in ("blue", "red"):
            for name in ("score", "win", "RP1", "RP2", "RP3"):
                self.assertEqual(compared[color][name], listed[color][name])


if __name__ == "__main__":
    unittest.main()
