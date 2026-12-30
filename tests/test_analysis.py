"""Run with: python -m unittest discover tests"""
import unittest

import cherrypy

import analysis
import metrics
import review
from tests import test_import as helpers


def match(number, red_score, blue_score, red=(1, 2, 3), blue=(4, 5, 6), red_fouls=0, level="qm"):
    def alliance(score, teams):
        return {"score": score, "team_keys": ["frc%d" % t for t in teams]}

    def breakdown(score, fouls):
        return {"totalPoints": score, "foulPoints": fouls}

    return {
        "comp_level": level,
        "match_number": number,
        "alliances": {"red": alliance(red_score, red), "blue": alliance(blue_score, blue)},
        "score_breakdown": {"red": breakdown(red_score, red_fouls), "blue": breakdown(blue_score, 0)},
    }


def scouted(**points):
    """{(1, 4): {...}} from scouted({"1_4": 50}) meaning match 1, team 4"""
    return {tuple(int(n) for n in k.split("_")): {"points": p, "key": "key" + k, "scout": "AA"} for k, p in points.items()}


class CompareTest(unittest.TestCase):
    def test_official_score_leaves_out_fouls_and_adjustments(self):
        self.assertEqual(review.official_score({"totalPoints": 100, "foulPoints": 12, "adjustPoints": -3}), 91)
        self.assertEqual(review.official_score({"totalPoints": 100}), 100)

    def test_difference_is_scouted_minus_official(self):
        records = scouted(**{"1_1": 40, "1_2": 30, "1_3": 20, "1_4": 10, "1_5": 10, "1_6": 10})
        rows, official = analysis.compare([match(1, 100, 25, red_fouls=10)], records)
        self.assertEqual(official, 2)
        red, blue = rows
        self.assertEqual((red["official"], red["scouted"], red["difference"]), (90, 90, 0))
        self.assertEqual((blue["official"], blue["scouted"], blue["difference"]), (25, 30, 5))

    def test_alliance_needs_all_three_robots_scouted(self):
        records = scouted(**{"1_1": 40, "1_2": 30, "1_4": 10, "1_5": 10, "1_6": 10})
        rows, official = analysis.compare([match(1, 100, 25)], records)
        self.assertEqual((official, [r["color"] for r in rows]), (2, ["blue"]))

    def test_schedule_decides_the_teams(self):
        # Team 9 was scouted in match 1 but isn't on the schedule, so it counts for nothing
        records = scouted(**{"1_1": 10, "1_2": 10, "1_3": 10, "1_9": 500})
        rows, _ = analysis.compare([match(1, 30, -1)], records)
        self.assertEqual([r["scouted"] for r in rows], [30])

    def test_skips_matches_without_official_scores(self):
        records = scouted(**{"1_1": 1, "1_2": 1, "1_3": 1, "1_4": 1, "1_5": 1, "1_6": 1})
        unplayed = match(1, -1, -1)
        no_breakdown = match(2, 10, 10)
        no_breakdown["score_breakdown"] = None
        playoff = match(1, 10, 10, level="sf")
        rows, official = analysis.compare([unplayed, no_breakdown, playoff], records)
        self.assertEqual((rows, official), ([], 0))

    def test_scouts_are_merged_and_counted_once_per_alliance(self):
        self.assertEqual(review.scout_name(" jS "), "JS")
        self.assertEqual(review.scout_name(None), "")
        rows = [{"scouts": ["AB", "CD"], "difference": 10}, {"scouts": ["AB"], "difference": -30}, {"scouts": ["CD"], "difference": 0}]
        table = analysis.scout_table(rows, minimum=2)
        self.assertEqual(table, [{"scout": "AB", "matches": 2, "signed": -10, "absolute": 20}, {"scout": "CD", "matches": 2, "signed": 5, "absolute": 5}])
        self.assertEqual(analysis.scout_table(rows, minimum=3), [])

    def test_headline(self):
        self.assertIsNone(analysis.headline([]))
        found = analysis.headline([{"difference": d} for d in (-10, -4, 2, 8, 20)])
        self.assertEqual((found["count"], found["error"], found["lean"], found["over"], found["under"]), (5, 8, 2, 60, 40))


class DatabaseTest(unittest.TestCase):
    setUp, tearDown, load = helpers.ImportTest.setUp, helpers.ImportTest.tearDown, helpers.ImportTest.load

    def test_scouted_points_ignore_flagged_records_and_tidy_initials(self):
        self.load(helpers.V2, helpers.v2(match=1, team=238, scouter="js", scored=100), helpers.v2(match=1, team=2067, scouter=" Js ", scored=50),
                  helpers.v2(match=1, team=1, scouter="XX", scored=70))
        self.conn.execute("UPDATE ScoutRecords SET Flag=1 WHERE Team=1")
        found = analysis.scouted_points(self.conn, helpers.EVENT)
        self.assertEqual(sorted(found), [(1, 238), (1, 2067)])
        self.assertEqual({v["scout"] for v in found.values()}, {"JS"})
        self.assertEqual(found[(1, 238)]["points"], 110)

    def test_consistency_and_scatter(self):
        self.load(helpers.V2, *[helpers.v2(match=m, team=238, scored=s) for m, s in enumerate((10, 20, 30, 40, 100), 1)],
                  helpers.v2(match=1, team=2067, scored=5))
        rows = analysis.consistency_rows(metrics.records(self.conn, helpers.EVENT), "TeleScored")
        top = rows[0]
        self.assertEqual((top["team"], top["median"], top["worst"], top["best"], top["low"], top["high"], top["width"]), (238, 30, 10, 100, 20, 40, 20))
        self.assertEqual(top["recent"], round((30 + 40 + 100) / 3, 2))
        points = analysis.scatter_rows(self.conn, helpers.EVENT, "TeleScored", "AutoFuel", "Averages")
        self.assertEqual({p["team"]: p["x"] for p in points}, {238: 40, 2067: 5})
        self.assertEqual(analysis.medians(points)["x"], 22.5)


class ParameterTest(unittest.TestCase):
    def test_unknown_statistics_are_refused(self):
        self.assertEqual(analysis.check_stat("Points"), "Points")
        for bad in ("Nope", "", "Points; DROP TABLE x", ["Points", "Match"], "Match"):
            with self.assertRaises(cherrypy.HTTPError) as caught:
                analysis.check_stat(bad)
            self.assertEqual(caught.exception.status, 400)

    def test_scatter_defaults(self):
        self.assertEqual(len(set(analysis.scatter_default("NoSuchStat", "AlsoNot"))), 2)
        self.assertEqual(analysis.scatter_default("TelePoints", "Points"), ["TelePoints", "Points"])

    def test_data_is_safe_in_a_page(self):
        from genshi.template import MarkupTemplate

        page = MarkupTemplate('<div xmlns:py="http://genshi.edgewall.org/" data-chart="${chart}"/>').generate(chart=analysis.json_text({"n": '<b>"&'}))
        html = page.render("html")
        self.assertEqual(html.count("<"), 2)  # only the div's own tags
        self.assertNotIn('<b>', html)


if __name__ == "__main__":
    unittest.main()
