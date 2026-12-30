"""Compares scouting records with the official results, to find the ones that look wrong.

When an alliance's scouted score is far from the official one, its records are left out of the
statistics until someone corrects them or says they're right. ScoutRecords.Flag says why a record
doesn't count: 1 means a person flagged it or the team wasn't in that match, 2 means its alliance's
score is too far off. A person's own choice on the website is always kept.
"""
import statistics

import tba

OFF = 2  # the Flag of a record that's left out because of its alliance's score

# How far off a score has to be: this part of the bigger of the two scores, and also this part of the
# event's usual score so that low scores aren't picked on. Tested on five events from 2025 and 2026.
LIMIT = 0.4
FLOOR = 0.2

# When more alliances than this are far off, the scoring or the form is more likely to be wrong than the
# scouts, so nothing is left out
MOST = 0.25
ALWAYS_ALLOWED = 3


def official_score(breakdown):
    """What the robots scored. Fouls come from the other alliance and adjustments are made later, so scouts see neither"""
    return breakdown["totalPoints"] - breakdown.get("foulPoints", 0) - breakdown.get("adjustPoints", 0)


def scout_name(initials):
    """Scouts type their initials in different ways ("JS", "Js", "jS ")"""
    return (initials or "").strip().upper()


def scouted_points(conn, event):
    """{(match, team): {points, key, scout}} for the records that nobody has flagged"""
    rows = conn.execute(
        "SELECT s.Match, s.Team, s.Points, s.RecordKey, r.Scouter FROM ScoutRecords s "
        "LEFT JOIN Records r ON r.RecordKey=s.RecordKey WHERE s.EventCode=? AND s.Flag IN (0, ?)",
        (event, OFF),
    )
    return {
        (int(row["Match"]), int(row["Team"])): {"points": row["Points"], "key": row["RecordKey"], "scout": scout_name(row["Scouter"])}
        for row in rows
    }


def compare(blue_alliance_matches, scouted):
    """
    Official and scouted score for every qualification alliance that has both, with all three robots scouted.
    The schedule decides which teams were on an alliance, because a record's robot position can be wrong.
    Returns (rows, how many alliances have an official score).
    """
    rows, official_count = [], 0
    for match, color, breakdown in results(blue_alliance_matches):
        official_count += 1
        teams = [int(k[3:]) for k in match["alliances"][color]["team_keys"] if k[3:].isdigit()]
        records = [scouted.get((match["match_number"], t)) for t in teams]
        if len(teams) != 3 or None in records:
            continue
        official = official_score(breakdown)
        points = round(sum(r["points"] for r in records), 2)
        rows.append({
            "match": match["match_number"],
            "color": color,
            "teams": [{"team": t, "key": r["key"]} for t, r in zip(teams, records)],
            "scouts": sorted({r["scout"] for r in records if r["scout"]}),
            "official": official,
            "scouted": points,
            "difference": round(points - official, 2),
        })
    return rows, official_count


def results(blue_alliance_matches):
    """(match, color, score breakdown) for each qualification alliance that has played"""
    for match in blue_alliance_matches:
        breakdown = match.get("score_breakdown")
        if match["comp_level"] == "qm" and breakdown:
            for color in ("red", "blue"):
                if match["alliances"][color]["score"] >= 0 and color in breakdown:
                    yield match, color, breakdown[color]


def far_off(rows):
    """The rows from compare() that are too far off to trust, the worst first"""
    if not rows:
        return []
    floor = FLOOR * statistics.median(r["official"] for r in rows)

    def share(row):
        return abs(row["difference"]) / max(row["official"], row["scouted"], 1)

    return sorted((r for r in rows if share(r) > LIMIT and abs(r["difference"]) > floor), key=lambda r: (-share(r), r["match"]))


class Review:
    """Everything that looks wrong at one event"""

    def __init__(self, conn, event, matches):
        self.matches = matches
        self.robots = tba.robots(matches)
        # What people chose on the website: 1 to leave a record out, 0 to count it
        self.chosen = {
            c["RecordKey"]: int(bool(float(c["Value"] or 0)))
            for c in conn.execute("SELECT RecordKey, Value FROM Corrections WHERE EventCode=? AND Field='Flag' ORDER BY Time, Id", (event,))
        }
        self.records = [dict(r) for r in conn.execute(
            "SELECT s.*, r.Robot AS _robot, r.Flag AS _imported FROM ScoutRecords s "
            "LEFT JOIN Records r ON r.RecordKey=s.RecordKey WHERE s.EventCode=? ORDER BY s.Match, s.Team", (event,)
        )]
        self.flags = {r["RecordKey"]: self._flag(r) for r in self.records}
        scouted = {
            (r["Match"], r["Team"]): {"points": r["Points"], "key": r["RecordKey"], "scout": ""}
            for r in self.records if not self.flags[r["RecordKey"]]
        }
        rows, self.official = compare(matches, scouted)
        self.off = [r for r in far_off(rows) if any(t["key"] not in self.chosen for t in r["teams"])]
        self.unreliable = len(self.off) > max(ALWAYS_ALLOWED, MOST * len(rows))
        if not self.unreliable:
            for row in self.off:
                for robot in row["teams"]:
                    if robot["key"] not in self.chosen:
                        self.flags[robot["key"]] = OFF

    def _flag(self, record):
        if record["RecordKey"] in self.chosen:
            return self.chosen[record["RecordKey"]]
        teams = self.robots.get(record["Match"])
        # Without a schedule, keep what was decided when it was imported
        return int(record["Team"] not in teams) if teams else int(record["_imported"] or 0)

    def scores(self):
        """Alliances that are far off, with what each robot usually scores to show which one is unusual"""
        counted = {}
        for r in self.records:
            if not self.flags[r["RecordKey"]]:
                counted.setdefault(r["Team"], []).append((r["RecordKey"], r["Points"]))
        points = {r["RecordKey"]: r["Points"] for r in self.records}
        for row in self.off:
            for robot in row["teams"]:
                others = [p for key, p in counted.get(robot["team"], []) if key != robot["key"]]
                robot["points"] = points[robot["key"]]
                robot["usual"] = round(statistics.median(others)) if len(others) >= 2 else None
            direction = 1 if row["difference"] > 0 else -1
            # Only worth pointing out if it would explain at least half of the difference
            known = [r for r in row["teams"] if r["usual"] is not None and (r["points"] - r["usual"]) * direction >= abs(row["difference"]) / 2]
            row["unusual"] = max(known, key=lambda r: (r["points"] - r["usual"]) * direction)["team"] if known else None
        return self.off

    def wrong_teams(self):
        """Records for a team that wasn't in that match, and who was in the position the scout chose"""
        scouted = {(r["Match"], r["Team"]) for r in self.records}
        found = []
        for r in self.records:
            teams = self.robots.get(r["Match"])
            if not teams or r["Team"] in teams or r["RecordKey"] in self.chosen:
                continue
            expected = next((t for t, position in teams.items() if position == r["_robot"]), None)
            found.append({
                "match": r["Match"], "team": r["Team"], "key": r["RecordKey"], "robot": r["_robot"],
                "expected": expected if (r["Match"], expected) not in scouted else None,
                "missing": sorted(t for t in teams if (r["Match"], t) not in scouted),
            })
        return found

    def disagreements(self, season):
        """What the referees recorded differently for one robot. Each season's disagreements() says what to compare"""
        check = getattr(season, "disagreements", None)
        if check is None:
            return []
        records = {(r["Match"], r["Team"]): r for r in self.records if r["RecordKey"] not in self.chosen}
        found = []
        for match, color, breakdown in results(self.matches):
            for number, key in enumerate(match["alliances"][color]["team_keys"], 1):
                record = records.get((match["match_number"], int(key[3:]) if key[3:].isdigit() else None))
                for question, scouted, official in check(record, breakdown, number) if record else ():
                    found.append({"match": record["Match"], "team": record["Team"], "key": record["RecordKey"], "question": question, "scouted": scouted, "official": official})
        return sorted(found, key=lambda f: (f["match"], f["team"]))

    def missing(self):
        """[(match, teams)] nobody scouted, up to the last match with any records"""
        scouted = {(r["Match"], r["Team"]) for r in self.records}
        last = max((r["Match"] for r in self.records), default=0)
        found = [(match, sorted(t for t in teams if (match, t) not in scouted)) for match, teams in sorted(self.robots.items()) if match <= last]
        return [(match, teams) for match, teams in found if teams]


def refresh(conn, event, matches=None):
    """Decides again which records count. Called whenever the records or the official results change"""
    found = Review(conn, event, tba.saved_matches(event) if matches is None else matches)
    changed = [(found.flags[r["RecordKey"]], r["RecordKey"]) for r in found.records if r["Flag"] != found.flags[r["RecordKey"]]]
    conn.executemany("UPDATE ScoutRecords SET Flag=? WHERE RecordKey=?", changed)
    return found
