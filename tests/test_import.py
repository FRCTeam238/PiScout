"""Run with: python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import scoutforms
import seasons
import store

season = seasons.load("2026test")
EVENT = "2026test"

V2 = ("EventCode,Scouter,Match,Robot,TeamNumber,StartingPosition,NoShow,AutoFuelPickup,AutoFuelScored,AutoFuelPassed,AutoCrossField,"
      "AutoClimb,Astop,TeleFuelPickup,TeleFuelScored,TeleFuelPassed,TeleShootingLocation,OutpostPass,TeleCrossField,Passing Method,"
      "ClimbPosition,ClimbLevel,DriveQuality,PlayedDefense,DefenseSkill,WasDefended,Card,Disabled,Comments")
V1 = ("EventCode,Scouter,Match,Robot,TeamNumber,StartingPosition,NoShow,AutoFuelScored,AutoFuelPickup,AutoShootingLocation,AutoHoardPass,"
      "AutoCrossField,AutoClimb,Astop,TeleFuelPickup,TeleFuelScored,TeleFuelPassed,TeleShootingLocation,OutpostPass,TeleCrossField,"
      "TeleRobotAction,ClimbPosition,ClimbLevel,Card,Disabled,Comments")
PIT = "EventCode,Scouter,TeamNumber,Batteries,Drivetrain,Weight,Width,FuelPickup,ShootLocation,BumpTrench,ClimbLevel,ClimbPosition,Comments"


def v2(match=1, team=238, robot="R1", scouter="AA", scored=100, climb="NoAttempt", card="NoCard", comment="", position="No"):
    return ('2026TEST,%s,%s,%s,%s,Depot,FALSE,"NeutralZ,Depot",10,5,No,NoAttempt,FALSE,No,%s,20,"Far,Close",TRUE,Trench,Shoot,%s,%s,4,FALSE,0,TRUE,%s,FALSE,%s'
            % (scouter, match, robot, team, scored, position, climb, card, comment))


def csv(*lines):
    return "\r\n".join(lines).encode("utf-8")


class ImportTest(unittest.TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        self.conn = store.connect(self.path)
        store.setup(self.conn, season)

    def tearDown(self):
        self.conn.close()
        os.remove(self.path)

    def load(self, *lines, schedules=None):
        return store.save_import(self.conn, season, scoutforms.read(csv(*lines), season.FORMS, EVENT, 2026), schedules)

    def row(self, team=238, match=1):
        return self.conn.execute("SELECT * FROM ScoutRecords WHERE Team=? AND Match=?", (str(team), str(match))).fetchone()

    def test_answers(self):
        self.load(V2, v2(climb="L2", comment="fast"))
        row = self.row()
        self.assertEqual((row["AutoFuel"], row["TeleScored"], row["Points"]), (10, 100, 130))
        self.assertEqual((row["AutoFuelPickupDepot"], row["AutoFuelPickupOutPost"], row["Defended"]), (1, 0, 1))
        self.assertEqual((row["ClimbLevel"], row["Comment"]), ("L2", "fast"))

    def test_failed_climb_costs_nothing(self):
        self.load(V2, v2(climb="Failed"))
        self.assertEqual(self.row()["Points"], 110)

    def test_team_text(self):
        self.load(V2, v2())
        text = {c: store.describe(season.MAIN_FORM, self.row(), f) for c, f in season.TEAM_TEXT.items()}
        self.assertEqual(text["auto"], "Start: Depot, Scored: 10, Passed: 5, Pickup: Depot NeutralZ")
        self.assertIn("Cross: Trench", text["teleop2"])

    def test_bad_cell_keeps_the_row(self):
        report = self.load(V2, v2(position="NoAttempt"))
        self.assertEqual(self.row()["TeleScored"], 100)
        self.assertIn("line 2: ClimbPosition left blank", report[0])

    def test_old_card_names(self):
        self.load(V2, v2(card="RedCard"))
        self.assertEqual(self.row()["Card"], "Red")

    def test_row_without_a_team_is_reported(self):
        report = self.load(V2, v2(), v2(match=2, team=""))
        self.assertTrue(any("line 3: ROW SKIPPED" in line for line in report))

    def test_unrecognized_files_change_nothing(self):
        self.load(V2, v2())
        lock = b",FRC 238,LAPTOP,28.03.2026 10:00,file:///C:/Users/;"
        for data in (b"", lock, csv(V2), csv(V2.replace("AutoFuelScored", "Mystery"), v2())):
            with self.assertRaises(scoutforms.FormError):
                scoutforms.read(data, season.FORMS, EVENT, 2026)
        self.assertIsNotNone(self.row())

    def test_header_error_names_the_column(self):
        with self.assertRaisesRegex(scoutforms.FormError, "column 9 is 'Mystery' but that form has AutoFuel"):
            scoutforms.read(csv(V2.replace("AutoFuelScored", "Mystery"), v2()), season.FORMS, EVENT, 2026)

    def test_windows_1252(self):
        data = csv(V2, v2(comment="QUOTE")).replace(b"QUOTE", b"it\x92s \x93fast\x94")
        store.save_import(self.conn, season, scoutforms.read(data, season.FORMS, EVENT, 2026))
        self.assertEqual(self.row()["Comment"], "it\u2019s \u201cfast\u201d")

    def test_two_form_versions_in_one_file(self):
        v1 = '2026TEST,AA,2,R1,238,Tower,FALSE,15,NeutralZ,Far,Pass,No,NoAttempt,FALSE,No,50,0,Far,FALSE,No,"Defense,Hoard",No,NoAttempt,NoCard,FALSE,'
        self.load(V2, v2(), V1, v1)
        old = self.row(match=2)
        self.assertEqual((old["AutoFuel"], old["Defense"], old["Defended"], old["PassingMethod"]), (15, 1, 0, ""))
        kept = self.conn.execute("SELECT Answers FROM Records WHERE Match=2").fetchone()[0]
        self.assertEqual(json.loads(kept)["AutoHoardPass"], "Pass")  # no longer asked, still stored

    def test_other_team(self):
        form = next(f for f in season.FORMS if f.name == "6329")
        with open(os.path.join(os.path.dirname(seasons.__file__), "y2026", "match_6329.json"), encoding="utf-8") as file:
            config = json.load(file)
        titles = []
        for field in (f for s in config["sections"] for f in s["fields"]):
            if field["type"] == "action-tracker":
                for action in field["actions"]:
                    titles += ["%s in Actions (count)" % action["label"], "%s in Actions (timestamps)" % action["label"]]
            else:
                titles.append(field["title"])
        answers = {"Scouter": "BB", "Robot": "B2", "Match": "1", "Team": "238", "StartingPosition": "OB", "AutoClimb": "Yes", "TeleScored": "80",
                   "ClimbLevel": "L1", "teleopActions_defense_count": "2"}
        self.load(",".join(titles), ",".join(answers.get(c.name, "") for c in form.columns))
        row = self.row()
        self.assertEqual((row["StartingPosition"], row["Defense"], row["Points"]), ("OutPost", 1, 105))

    def test_schedule(self):
        schedules = {EVENT: {1: {238: "R1", 1350: "R3", 58: "B1"}}}
        report = self.load(V2, v2(team=1350, robot="R3", scored=7), v2(team=1350, robot="R1", scored=99), v2(team=85, robot="B1"), schedules=schedules)
        self.assertEqual(self.row(1350)["TeleScored"], 7)  # the later row was really 238
        self.assertTrue(any("line 3: not used" in line and line.endswith("R1 was 238") for line in report))
        self.assertEqual(self.row(85)["Flag"], 1)

    def test_corrections_survive_imports(self):
        self.load(V2, v2(), v2(team=1350, robot="R3"))
        store.correct(self.conn, season, self.row()["RecordKey"], {"TeleScored": 50, "Flag": 1})
        store.correct(self.conn, season, self.row(1350)["RecordKey"], {store.DELETED: 1})
        self.load(V2, v2(), v2(team=1350, robot="R3"), v2(match=2))
        self.assertEqual((self.row()["TeleScored"], self.row()["Points"], self.row()["Flag"]), (50, 60, 1))
        self.assertIsNone(self.row(1350))

    def test_correcting_the_team_number(self):
        self.load(V2, v2(team=328))
        store.correct(self.conn, season, self.row(328)["RecordKey"], {"Team": 238})
        self.load(V2, v2(team=328))
        self.assertIsNone(self.row(328))
        self.assertEqual(self.row(238)["TeleScored"], 100)

    def test_import_replaces_only_its_own_data(self):
        self.load(V2, v2(), v2(match=2))
        self.load(PIT, "2026TEST,AA,238,8,Swerve,110,30,Both,\"Far,Close\",Both,No,No,nice")
        self.load(V2, v2(match=2))
        self.assertIsNone(self.row(match=1))
        pit = self.conn.execute("SELECT * FROM PitRecords").fetchone()
        self.assertEqual((pit["Drivetrain"], pit["ShootLocationFar"], pit["ClimbLevel"], pit["Comment"]), ("Swerve", 1, "NoAttempt", "nice"))

    def test_sync_can_be_repeated(self):
        self.load(V2, v2(comment="hello"))
        store.correct(self.conn, season, self.row()["RecordKey"], {"TeleScored": 50})
        bundle = json.loads(json.dumps(store.export(self.conn, EVENT)))
        remote = store.connect(":memory:")
        store.setup(remote, season)
        for _ in range(2):
            store.sync(remote, season, bundle)
        rows = remote.execute("SELECT TeleScored, Comment FROM ScoutRecords").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(50, "hello")])
        remote.close()

    def test_adding_a_question_only_needs_the_config(self):
        self.load(V2, v2())
        here = os.path.join(os.path.dirname(seasons.__file__), "y2026", "match_v2.json")
        with open(here, encoding="utf-8") as file:
            config = json.load(file)
        config["sections"][2]["fields"].insert(1, {"title": "Fuel Dropped", "type": "counter", "code": "TeleDropped"})
        changed = os.path.join(tempfile.gettempdir(), "piscout_test_form.json")
        with open(changed, "w", encoding="utf-8") as file:
            json.dump(config, file)
        self.addCleanup(os.remove, changed)

        new_form = scoutforms.Form("match v3", "match", changed, names={**season._NAMES, "hoardPassA": "PassingMethod", "driveSkill2": "DriveQuality",
                                   "playDefense": "Defense", "defSkill": "DefenseSkill", "defended": "Defended"}, headers=season._MATCH_HEADERS)
        new_season = types.SimpleNamespace(**vars(season))
        new_season.MAIN_FORM, new_season.FORMS = new_form, [new_form, *season.FORMS]
        store.setup(self.conn, new_season)  # what happens when the server starts
        self.assertEqual((self.row()["TeleScored"], self.row()["TeleDropped"]), (100, 0))

        cells = v2(match=2).replace(",No,100,20,", ",No,3,100,20,")
        imported = scoutforms.read(csv(V2.replace("TeleFuelPickup,", "TeleFuelPickup,TeleDropped,"), cells), new_season.FORMS, EVENT, 2026)
        store.save_import(self.conn, new_season, imported)
        self.assertEqual((self.row(match=2)["TeleDropped"], self.row(match=2)["TeleScored"]), (3, 100))

    def test_repeated_code_is_caught(self):
        here = os.path.join(os.path.dirname(seasons.__file__), "y2026", "match_v2.json")
        with self.assertRaisesRegex(scoutforms.FormError, "more than one question: Match"):
            scoutforms.Form("bad", "match", here, names={**season._NAMES, "DEg": "Match"})

    def test_event_codes(self):
        def event(*codes, default=EVENT):
            rows = [v2(match=n).replace("2026TEST", code, 1) for n, code in enumerate(codes, 1)]
            imported = scoutforms.read(csv(V2, *rows), season.FORMS, default, 2026)
            return [r["event"] for r in imported.records], [message for _, message in imported.problems]

        self.assertEqual(event("", "2026OTHER"), ([EVENT, "2026other"], []))
        codes, problems = event("TEST", "Test")
        self.assertEqual(codes, [EVENT, EVENT])
        self.assertEqual(len(problems), 1)  # one message, not one per row
        # dragging the code down the sheet counts the year up
        codes, problems = event("2026TEST", "2027TEST", "2028TEST")
        self.assertEqual(codes, [EVENT] * 3)
        self.assertIn("2027TEST to 2028TEST has the wrong year", problems[0])
        # a different event from another year is left out
        codes, problems = event("2026TEST", "2025OTHER")
        self.assertEqual(codes, [EVENT])
        self.assertIn("ROW SKIPPED", problems[0])
        # the district championship without its division number
        self.assertEqual(event("2026NECMP", default="2026necmp2")[0], ["2026necmp2"])

    def test_sync_refuses_another_season(self):
        with self.assertRaisesRegex(ValueError, "set up for 2026"):
            store.sync(self.conn, season, {"event": "2025test", "records": [{}], "corrections": []})


class SeasonsTest(unittest.TestCase):
    """Checks every season folder, including ones added later"""

    def test_seasons(self):
        folder = os.path.dirname(seasons.__file__)
        years = sorted(name[1:] for name in os.listdir(folder) if name.startswith("y") and name[1:].isdigit())
        self.assertIn("2026", years)
        for year in years:
            with self.subTest(year=year):
                s = seasons.load(year + "test")
                self.assertEqual(s.YEAR, int(year))
                self.assertIn(s.MAIN_FORM, s.FORMS)
                self.assertIn(s.PIT_FORM, s.FORMS)
                have = store._scout_columns(s)
                self.assertIn("Defense", have)
                self.assertLessEqual(set(s.DISPLAY) | set(s.CHART), {name for name, kind in have.items() if kind == "NUMERIC"})
                self.assertLessEqual(set(s.PIT_DISPLAY), {q.name for q in s.PIT_FORM.questions})
                blank = {name: "" if kind == "TEXT" else 0 for name, kind in have.items()}
                for column, fields in s.TEAM_TEXT.items():
                    self.assertIn(column, ("auto", "teleop1", "teleop2", "other"))
                    self.assertEqual(store.describe(s.MAIN_FORM, blank, fields), "")
                self.assertEqual(set(s.predict(year + "test", [blank] * 3)), {"score", "RP1", "RP2", "RP3"})
                self.assertGreater(s.WIN_RP, s.TIE_RP)
                self.assertEqual(len(s.BONUSES), 3)

    def test_2025(self):
        s = seasons.load("2025test")
        heading = ["EventCode"] + [c.name for c in s.MAIN_FORM.columns]
        answers = {"EventCode": "TEST", "Match": "1", "Team": "238", "Leave": "TRUE", "AutoCoralLvl4": "1", "TeleCoralLvl4": "2", "TeleNet": "1",
                   "AutoDislodge": "FALSE", "TeleDislodge": "TRUE", "Endgame": "Deep", "DefenseDefended": "Both"}
        conn = store.connect(":memory:")
        store.setup(conn, s)
        rows = csv(",".join(heading), ",".join(answers.get(name, "") for name in heading))
        store.save_import(conn, s, scoutforms.read(rows, s.FORMS, "2025test", 2025))
        row = conn.execute("SELECT * FROM ScoutRecords").fetchone()
        self.assertEqual((row["EventCode"], row["Points"], row["Defense"], row["Defended"]), ("2025test", 3 + 7 + 10 + 4 + 12, 1, 1))
        self.assertEqual((row["AutoDislodge"], row["TeleDislodge"]), (0, 1))  # was yes/no before it was a count
        self.assertEqual(store.describe(s.MAIN_FORM, row, s.TEAM_TEXT["other"]), "Defense: 1, Defended: 1")
        conn.close()


if __name__ == "__main__":
    unittest.main()
