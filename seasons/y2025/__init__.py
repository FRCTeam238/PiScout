"""Everything PiScout needs to know about the 2025 game. See y2026 for what each part does."""
import os

from scoutforms import Form

YEAR = 2025


def _config(name):
    return os.path.join(os.path.dirname(__file__), name)


# ---------------------------------------------------------------- Forms

# These were yes/no questions until the district championship, under the same column heading
_WAS_YES_NO = {"TRUE": 1, "FALSE": 0}

MAIN_FORM = Form(
    "match",
    "match",
    _config("match.json"),
    names={
        "scouter": "Scouter",
        "matchNumber": "Match",
        "robot": "Robot",
        "teamNumber": "Team",
        "start": "StartingPosition",
        "noShow": "NoShow",
        "cagePos": "CagePosition",
        "atimer": "AutoTimer",
        "leave": "Leave",
        "coralL1A": "AutoCoralLvl1",
        "coralL2A": "AutoCoralLvl2",
        "coralL3A": "AutoCoralLvl3",
        "coralL4A": "AutoCoralLvl4",
        "coralPA": "AutoCoralPickup",
        "algaeNetA": "AutoNet",
        "algaePA": "AutoProcessor",
        "algaeDA": "AutoDislodge",
        "auf": "AStop",
        "coralL1T": "TeleCoralLvl1",
        "coralL2T": "TeleCoralLvl2",
        "coralL3T": "TeleCoralLvl3",
        "coralL4T": "TeleCoralLvl4",
        "coralPT": "TeleCoralPickup",
        "algaeBT": "TeleNet",
        "algaePT": "TeleProcessor",
        "algaeDT": "TeleDislodge",
        "CFPDT": "CrossedField",
        "FoulTech": "CageFoul",
        "etimer": "EndgameTime",
        "epo": "Endgame",
        "oskill": "OffenseSkill",
        "Dd": "DefenseDefended",
        "dskill": "DefenseSkill",
        "yc": "Card",
        "DEg": "Disabled",
        "co": "Comments",
    },
    headers={
        "Team": ["TeamNumber"],
        "AutoCoralLvl1": ["AutoCoral1"],
        "AutoCoralLvl2": ["AutoCoral2"],
        "AutoCoralLvl3": ["AutoCoral3"],
        "AutoCoralLvl4": ["AutoCoral4"],
        "AutoDislodge": ["AutoDislodgedAlgae"],
        "TeleCoralLvl1": ["TeleCoral1"],
        "TeleCoralLvl2": ["TeleCoral2"],
        "TeleCoralLvl3": ["TeleCoral3"],
        "TeleCoralLvl4": ["TeleCoral4"],
        "TeleDislodge": ["TeleDislodgedAlgae"],
        "CageFoul": ["TouchedOpposingCage"],
        "EndgameTime": ["EndgameTimer"],
        "Endgame": ["EndPosition"],
        "DefenseDefended": ["PlayedDefense/Defended"],
        "DefenseSkill": ["DefensiveSkill"],
        "Coop": ["Coopertition"],
    },
    values={"AutoDislodge": _WAS_YES_NO, "TeleDislodge": _WAS_YES_NO},
)

PIT_FORM = Form(
    "pit",
    "pit",
    _config("pit.json"),
    names={
        "scouter": "Scouter",
        "teamNumber": "Team",
        "PitOrg": "PitOrganization",
        "Wiring": "WiringQuality",
        "Bumper": "BumperQuality",
        "bat": "Batteries",
        "DT": "Drivetrain",
        "weight": "Weight",
        "size": "Width",
        "coral": "Coral",
        "coralPickup": "Pickup",
        "coral1": "L1",
        "coral2": "L2",
        "coral3": "L3",
        "coral4": "L4",
        "algae": "Algae",
        "algaeNet": "Net",
        "algaeProcessor": "Proc",
        "hpAlgaeNet": "HP",
        "shallow": "Shallow",
        "deep": "Deep",
        "co": "Comments",
    },
    headers={"Team": ["TeamNumber"]},
)

FORMS = [MAIN_FORM, PIT_FORM]

# ---------------------------------------------------------------- Scoring

WIN_RP, TIE_RP = 3, 1
BONUSES = ("Auto", "Coral", "Barge")  # RP1, RP2 and RP3 in predict()

BARGE_POINTS = {"Park": 2, "Shallow": 6, "Deep": 12}
AUTO_CORAL_POINTS = (3, 4, 6, 7)
TELE_CORAL_POINTS = (2, 3, 4, 5)
LEVELS = (1, 2, 3, 4)
CORAL_SPACES = {4: 12, 3: 12, 2: 12}
NET_SPACES = 9


def metrics(row):
    auto = [row["AutoCoralLvl%d" % n] for n in LEVELS]
    tele = [row["TeleCoralLvl%d" % n] for n in LEVELS]
    coral = sum(n * p for n, p in zip(auto + tele, AUTO_CORAL_POINTS + TELE_CORAL_POINTS))
    algae = 4 * (row["AutoNet"] + row["TeleNet"]) + 2 * (row["AutoProcessor"] + row["TeleProcessor"])
    barge = BARGE_POINTS.get(row["Endgame"], 0)
    return {
        "Barge": barge,
        "FailedClimb": int(row["Endgame"] == "Fail"),
        "Defense": int(row["DefenseDefended"] in ("Defense", "Both")),
        "Defended": int(row["DefenseDefended"] in ("Defended", "Both")),
        "AlgaePoints": algae,
        "AutoCoral": sum(auto),
        "TeleCoral": sum(tele),
        "CoralPoints": coral,
        "Points": algae + coral + barge + 3 * row["Leave"],
    }


def predict(event, averages):
    def total(*names):
        return sum(a[name] for a in averages for name in names)

    coral = {n: total("AutoCoralLvl%d" % n, "TeleCoralLvl%d" % n) for n in LEVELS}
    # Coral that doesn't fit on a full level goes on the one below
    for level, spaces in CORAL_SPACES.items():
        extra = max(coral[level] - spaces, 0)
        coral[level] -= extra
        coral[level - 1] += extra
    net = min(total("AutoNet", "TeleNet"), NET_SPACES)
    processor = min(total("AutoProcessor", "TeleProcessor"), NET_SPACES - net)
    barge = total("Barge")

    score = 3 * total("Leave") + barge + 4 * net + 2 * processor
    score += sum(coral[n] * points for n, points in zip(LEVELS, TELE_CORAL_POINTS))
    score += sum(total("AutoCoralLvl%d" % n) * (a - t) for n, a, t in zip(LEVELS, AUTO_CORAL_POINTS, TELE_CORAL_POINTS))

    everyone_leaves = len(averages) == 3 and all(a["Leave"] > 0.5 for a in averages)
    levels_done = sum(coral[n] >= 5 for n in LEVELS) + (processor >= 2)
    return {
        "score": score,
        "RP1": int(everyone_leaves and any(a["AutoCoral"] > 0.5 for a in averages)),
        "RP2": int(levels_done >= 4),
        "RP3": int(barge >= 12),
    }


# ---------------------------------------------------------------- Display

DISPLAY = ["Team", "Points", "CoralPoints", "AlgaePoints", "Barge", "AutoCoral", "TeleCoral", "Defense"]

CHART = ["Points", "AutoCoral", "TeleCoral", "CoralPoints", "AlgaePoints", "Barge"]

PIT_DISPLAY = ["L1", "L2", "L3", "L4", "Net", "Proc", "Shallow", "Deep"]

TEAM_TEXT = {
    "auto": [
        ("Start", "StartingPosition"),
        ("L1", "AutoCoralLvl1"),
        ("L2", "AutoCoralLvl2"),
        ("L3", "AutoCoralLvl3"),
        ("L4", "AutoCoralLvl4"),
        ("Pickup", "AutoCoralPickup"),
        ("Leave", "Leave"),
        ("Net", "AutoNet"),
        ("Proc", "AutoProcessor"),
        ("Dislodge", "AutoDislodge"),
        ("A-Stop", "AStop"),
        ("Sec", "AutoTimer"),
    ],
    "teleop1": [
        ("L1", "TeleCoralLvl1"),
        ("L2", "TeleCoralLvl2"),
        ("L3", "TeleCoralLvl3"),
        ("L4", "TeleCoralLvl4"),
        ("Pickup", "TeleCoralPickup"),
        ("Net", "TeleNet"),
        ("Proc", "TeleProcessor"),
        ("Dislodge", "TeleDislodge"),
    ],
    "teleop2": [
        ("Cross", "CrossedField"),
        ("End", "Endgame"),
        ("Sec", "EndgameTime"),
        ("OSkill", "OffenseSkill"),
        ("DSkill", "DefenseSkill"),
    ],
    "other": [
        ("Defense", "Defense"),
        ("Defended", "Defended"),
        ("Disabled", "Disabled"),
        ("Coop", "Coop"),
        ("No Show", "NoShow"),
        ("Cage Foul", "CageFoul"),
        ("Card", "Card"),
    ],
}
