"""Everything PiScout needs to know about the 2026 game.

The questions themselves live in the QRScout configs next to this file. To change the
form, save the new config here and point MAIN_FORM at it. Keep the old config in FORMS so
data collected with it still imports.
"""
import os

from scoutforms import Form

YEAR = 2026


def _config(name):
    return os.path.join(os.path.dirname(__file__), name)


# ---------------------------------------------------------------- Forms

# Other spellings of the key columns, used in the header rows of our sheets
_HEADERS = {"Team": ["TeamNumber"]}

_NAMES = {
    "scouter": "Scouter",
    "matchNumber": "Match",
    "robot": "Robot",
    "teamNumber": "Team",
    "start": "StartingPosition",
    "noShow": "NoShow",
    "fuelPickA": "AutoFuelPickup",
    "fuelScoredA": "AutoFuel",
    "fuelPassA": "AutoPassed",
    "crossFieldA": "AutoCrossField",
    "climbL1A": "AutoClimb",
    "stopA": "AStop",
    "fuelPickT": "TeleFuelPickup",
    "fuelScoredT": "TeleScored",
    "fuelPass": "TelePassed",
    "shootLT": "TeleShootingLocation",
    "passOut": "OutpostPass",
    "crossFieldT": "TeleCrossField",
    "climbPos": "ClimbPosition",
    "climbLev": "ClimbLevel",
    "yc": "Card",
    "DEg": "Disabled",
    "co": "Comments",
}

_MATCH_HEADERS = {
    **_HEADERS,
    "AutoFuel": ["AutoFuelScored"],
    "AutoPassed": ["AutoFuelPassed"],
    "TeleScored": ["TeleFuelScored"],
    "TelePassed": ["TeleFuelPassed"],
    "Defense": ["PlayedDefense"],
    "Defended": ["WasDefended"],
}

# Tablets recorded cards this way for part of the season
_CARDS = {"Card": {"YellowCard": "Yellow", "RedCard": "Red"}}


def _from_v1(answers):
    """Defense was part of a Robot Action question until the North Shore debrief"""
    actions = answers["TeleRobotAction"]
    if actions is not None:
        answers["Defense"] = "Defense" in actions
        answers["Defended"] = "Defended" in actions


def _from_6329(answers):
    defense = answers["teleopActions_defense_count"]
    answers["Defense"] = None if defense is None else defense > 0


MAIN_FORM = Form(
    "match v2",
    "match",
    _config("match_v2.json"),
    names={
        **_NAMES,
        "hoardPassA": "PassingMethod",  # this code meant something else in v1
        "driveSkill2": "DriveQuality",
        "playDefense": "Defense",
        "defSkill": "DefenseSkill",
        "defended": "Defended",
    },
    headers=_MATCH_HEADERS,
    values=_CARDS,
)

PIT_FORM = Form(
    "pit",
    "pit",
    _config("pit.json"),
    names={
        "scouter": "Scouter",
        "teamNumber": "Team",
        "bat": "Batteries",
        "DT": "Drivetrain",
        "weight": "Weight",
        "size": "Width",
        "pickupFuel": "FuelPickup",
        "shootLocation": "ShootLocation",
        "bumpTrench": "BumpTrench",
        "climbLevel": "ClimbLevel",
        "climb": "ClimbPosition",
        "co": "Comments",
    },
    headers=_HEADERS,
    values={"ClimbLevel": {"No": "NoAttempt"}},  # recorded as No before UNH
)

FORMS = [
    MAIN_FORM,
    PIT_FORM,
    Form(
        "match v1",
        "match",
        _config("match_v1.json"),
        names={
            **_NAMES,
            "shootLA": "AutoShootingLocation",
            "hoardPassA": "AutoHoardPass",
            "robotActionT": "TeleRobotAction",
        },
        headers=_MATCH_HEADERS,
        values=_CARDS,
        convert=_from_v1,
    ),
    Form(
        "6329",
        "match",
        _config("match_6329.json"),
        names={
            "scouter": "Scouter",
            "driverStation": "Robot",
            "matchNumber": "Match",
            "robot": "Team",
            "startPos": "StartingPosition",
            "noShow": "NoShow",
            "autoFuelScored": "AutoFuel",
            "autoClimbed": "AutoClimb",
            "teleFuelScored": "TeleScored",
            "climbed": "ClimbLevel",
            "climbPos": "ClimbPosition",
            "robotDefended": "Defended",
            "died": "Disabled",
            "scoringEff": "DriveQuality",
            "defSkill": "DefenseSkill",
            "co": "Comments",
        },
        values={
            "StartingPosition": {"NS": "No", "OT": "OutPost", "OB": "OutPost", "H": "Tower", "DB": "Depot", "DT": "Depot"},
            "AutoClimb": {"No": "NoAttempt", "Yes": "Climbed", "F": "Failed"},
            "ClimbLevel": {"No": "NoAttempt", "F": "Failed"},
            "ClimbPosition": {"Mid": "Middle", "Out": "Half", "Dep": "Half"},
        },
        convert=_from_6329,
    ),
]

# ---------------------------------------------------------------- Scoring

WIN_RP, TIE_RP = 3, 1
BONUSES = ("Energized", "Supercharged", "Traversal")  # RP1, RP2 and RP3 in predict()

AUTO_CLIMB_POINTS = {"Climbed": 15}
CLIMB_POINTS = {"L1": 10, "L2": 20, "L3": 30}

# Fuel, fuel, and tower points needed for each ranking point
RP_THRESHOLDS = (100, 360, 50)
RP_THRESHOLDS_DISTRICT_CHAMPIONSHIP = (240, 360, 50)
RP_THRESHOLDS_CHAMPIONSHIP = (360, 500, 50)
CHAMPIONSHIP_DIVISIONS = ("arc", "cur", "dal", "gal", "hop", "joh", "mil", "new")


def metrics(row):
    """
    Numbers calculated from one match record. They can be used anywhere a question can.
    Every season needs a Defense value, from here or from a question, for the No Defense display.
    """
    auto_climb = AUTO_CLIMB_POINTS.get(row["AutoClimb"], 0)
    climb = CLIMB_POINTS.get(row["ClimbLevel"], 0)
    auto = row["AutoFuel"] + auto_climb
    tele = row["TeleScored"] + climb
    return {
        "AutoClimbPoints": auto_climb,
        "ClimbPoints": climb,
        "AutoPoints": auto,
        "TelePoints": tele,
        "Points": auto + tele,
    }


def disagreements(record, official, robot):
    """
    [(question, what was scouted, what was official)] that differ for one robot, for the Check records page.
    official is The Blue Alliance's score breakdown for the alliance, where robots are numbered from 1.
    """
    found = []
    auto = official.get("autoTowerRobot%d" % robot)
    if auto and (auto != "None") != (record["AutoClimb"] == "Climbed"):
        found.append(("Auto climb", record["AutoClimb"] or "Blank", "No climb" if auto == "None" else "Climbed"))
    end = official.get("endGameTowerRobot%d" % robot)
    level = {"Level1": "L1", "Level2": "L2", "Level3": "L3"}.get(end)
    if end and level != (record["ClimbLevel"] if record["ClimbLevel"] in CLIMB_POINTS else None):
        found.append(("Climb level", record["ClimbLevel"] or "Blank", level or "No climb"))
    return found


def thresholds(event):
    code = event[4:].rstrip("0123456789")  # necmp1 and necmp2 are divisions of necmp
    if code in CHAMPIONSHIP_DIVISIONS:
        return RP_THRESHOLDS_CHAMPIONSHIP
    return RP_THRESHOLDS_DISTRICT_CHAMPIONSHIP if code.endswith("cmp") else RP_THRESHOLDS


def predict(event, averages):
    """
    The score and ranking points of an alliance whose teams do this. It's given their averages for
    the score, and one match from each of them, many times over, for the chance of each ranking point.
    """
    fuel = sum(a["AutoFuel"] + a["TeleScored"] for a in averages)
    climb = sum(a["AutoClimbPoints"] + a["ClimbPoints"] for a in averages)
    limits = thresholds(event)
    return {
        "score": sum(a["Points"] for a in averages),
        "RP1": int(fuel >= limits[0]),
        "RP2": int(fuel >= limits[1]),
        "RP3": int(climb >= limits[2]),
    }


# ---------------------------------------------------------------- Display

# Columns on the home page and picklists
DISPLAY = ["Team", "Points", "AutoPoints", "TelePoints", "TelePassed", "DriveQuality", "Defense", "Disabled"]

# Lines on the team and compare charts
CHART = ["Points", "AutoFuel", "AutoClimbPoints", "TeleScored", "TelePassed", "ClimbPoints"]

# Pit answers on the compare alliances page
PIT_DISPLAY = ["Drivetrain", "ShootLocation", "ClimbLevel", "BumpTrench"]

# The match table on the team page: which answers go in each column, and their labels.
# Answers that are blank, zero, FALSE or "No" are left out.
TEAM_TEXT = {
    "auto": [
        ("Start", "StartingPosition"),
        ("Scored", "AutoFuel"),
        ("Passed", "AutoPassed"),
        ("Pickup", "AutoFuelPickup"),
        ("Cross", "AutoCrossField"),
        ("Climb", "AutoClimb"),
    ],
    "teleop1": [
        ("Scored", "TeleScored"),
        ("Passed", "TelePassed"),
        ("Pickup", "TeleFuelPickup"),
        ("Shoot", "TeleShootingLocation"),
    ],
    "teleop2": [
        ("Outpost Pass", "OutpostPass"),
        ("PassType", "PassingMethod"),
        ("Cross", "TeleCrossField"),
        ("Climb", "ClimbLevel"),
        ("Position", "ClimbPosition"),
    ],
    "other": [
        ("Drive", "DriveQuality"),
        ("Defense", "Defense"),
        ("Skill", "DefenseSkill"),
        ("Defended", "Defended"),
        ("A-Stop", "AStop"),
        ("Disabled", "Disabled"),
        ("No Show", "NoShow"),
        ("Card", "Card"),
    ],
}
