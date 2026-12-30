"""Where scouting data is kept.

Records      what the scouts recorded, exactly as imported. Answers are JSON, so changing
             the form never changes the database. Re-importing an event replaces these.
Corrections  edits, flags and deletions made on the website. Imports never touch these.

ScoutRecords and PitRecords combine the two into one column per question for the web
pages. They are rebuilt from the tables above and are safe to drop at any time.
"""
import collections
import json
import sqlite3
import time
import uuid

import review

DELETED = "_deleted"
NOTHING = ("", "No", "NoAttempt", "NoCard")


def connect(path):
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


# ---------------------------------------------------------------- Columns


def columns(form):
    """The database columns for a form's questions: {name: kind}. A multi-select gets one per choice."""
    found = {}
    for question in form.questions:
        if question.kind == "multi":
            for choice in question.choices:
                if choice.lower() not in ("no", "none"):
                    found[question.name + choice] = "bool"
        else:
            found[question.name] = question.kind
    return found


def flatten(form, answers):
    """Answers as one value per column. Unanswered questions become 0 or an empty string."""
    row = {}
    for question in form.questions:
        value = answers.get(question.name)
        if question.kind == "multi":
            for choice in question.choices:
                if choice.lower() not in ("no", "none"):
                    row[question.name + choice] = int(choice in (value or []))
        elif question.kind in ("number", "bool"):
            row[question.name] = round(float(value), 2) if isinstance(value, float) else int(value or 0)
        else:
            row[question.name] = value or ""
    return row


def describe(form, row, fields):
    """Short text for a list of (label, question or metric name), leaving out anything that didn't happen"""
    questions = {q.name: q for q in form.questions}
    parts = []
    for label, name in fields:
        question = questions.get(name)
        if question is None:  # a metric
            if row[name]:
                parts.append("%s: %s" % (label, row[name]))
        elif question.kind == "multi":
            picked = [c for c in question.choices if name + c in row.keys() and row[name + c]]
            if picked:
                parts.append(label + ": " + " ".join(picked))
        elif question.kind == "bool":
            if row[name]:
                parts.append(label)
        elif row[name] and row[name] not in NOTHING:
            parts.append("%s: %s" % (label, row[name]))
    return ", ".join(parts)


# ---------------------------------------------------------------- Tables


def setup(conn, season):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS Events (EventCode TEXT PRIMARY KEY, StartDate TEXT, EndDate TEXT, Name TEXT);
        CREATE TABLE IF NOT EXISTS Teams (TeamNumber INTEGER PRIMARY KEY, Name TEXT, Comments TEXT);
        CREATE TABLE IF NOT EXISTS Participation (TeamNumber INTEGER, EventCode TEXT, PRIMARY KEY (EventCode, TeamNumber));
        CREATE TABLE IF NOT EXISTS Picklists (
            Id TEXT PRIMARY KEY, EventCode TEXT, Name TEXT, Weights TEXT, Created REAL, Updated REAL, Deleted INTEGER);
        CREATE TABLE IF NOT EXISTS PicklistTeams (
            ListId TEXT, Team INTEGER, Status TEXT, Rank INTEGER, Note TEXT, PRIMARY KEY (ListId, Team));
        CREATE TABLE IF NOT EXISTS Drafts (
            EventCode TEXT PRIMARY KEY, Teams TEXT, Alliances INTEGER, Rounds INTEGER, Steps TEXT, Updated REAL);
        CREATE TABLE IF NOT EXISTS Records (
            Id INTEGER PRIMARY KEY, RecordKey TEXT UNIQUE, Kind TEXT, Form TEXT, EventCode TEXT, Match INTEGER, Team INTEGER,
            Robot TEXT, Scouter TEXT, Comment TEXT, Flag INTEGER, Answers TEXT);
        CREATE INDEX IF NOT EXISTS RecordsByEvent ON Records (EventCode, Kind);
        CREATE TABLE IF NOT EXISTS Corrections (Id TEXT PRIMARY KEY, EventCode TEXT, RecordKey TEXT, Field TEXT, Value, Time REAL);
        """
    )
    # These two only hold copies, so when the form changes they are simply made again
    wanted = {"ScoutRecords": _scout_columns(season), "PitRecords": _pit_columns(season)}
    changed = False
    for table, types in wanted.items():
        if {r["name"]: r["type"] for r in conn.execute("PRAGMA table_info(%s)" % table)} != types:
            conn.execute("DROP TABLE IF EXISTS %s" % table)
            key = "EventCode, Match, Team" if table == "ScoutRecords" else "TeamNumber"
            conn.execute("CREATE TABLE %s (%s, PRIMARY KEY (%s))" % (table, ", ".join('"%s" %s' % n for n in types.items()), key))
            changed = True
    if changed:
        for row in conn.execute("SELECT DISTINCT EventCode FROM Records WHERE EventCode LIKE ?", ("%d%%" % season.YEAR,)).fetchall():
            rebuild(conn, season, row["EventCode"])
    conn.commit()


# The types matter: without them SQLite doesn't consider the text "238" from a web request equal to 238
def _types(kinds):
    return {name: "TEXT" if kind in ("text", "choice") else "NUMERIC" for name, kind in kinds.items()}


def _scout_columns(season):
    questions = _types(columns(season.MAIN_FORM))
    blank = {name: "" if kind == "TEXT" else 0 for name, kind in questions.items()}
    return {
        **{"EventCode": "TEXT", "Match": "NUMERIC", "Team": "NUMERIC"},
        **questions,
        **{"Flag": "NUMERIC", "Comment": "TEXT"},
        **{name: "NUMERIC" for name in season.metrics(blank)},
        **{"RecordKey": "TEXT"},
    }


def _pit_columns(season):
    return {"TeamNumber": "NUMERIC", **_types(columns(season.PIT_FORM)), "Comment": "TEXT"}


def _insert(conn, table, row):
    conn.execute(
        "INSERT OR REPLACE INTO %s (%s) VALUES (%s)" % (table, ", ".join('"%s"' % n for n in row), ",".join("?" * len(row))),
        list(row.values()),
    )


def rebuild(conn, season, event):
    """Makes the web pages' copy of an event again from its records and corrections"""
    changes = {}
    for c in conn.execute("SELECT * FROM Corrections WHERE EventCode=? ORDER BY Time, Id", (event,)):
        changes.setdefault(c["RecordKey"], {})[c["Field"]] = c["Value"]

    conn.execute("DELETE FROM ScoutRecords WHERE EventCode=?", (event,))
    valid = _scout_columns(season)
    for r in conn.execute("SELECT * FROM Records WHERE EventCode=? AND Kind='match' ORDER BY Id", (event,)).fetchall():
        row = {"EventCode": event, "Match": r["Match"], "Team": r["Team"], "Flag": r["Flag"], "Comment": r["Comment"]}
        row.update(flatten(season.MAIN_FORM, json.loads(r["Answers"])))
        change = changes.get(r["RecordKey"], {})
        if change.get(DELETED):
            continue
        row.update({field: value for field, value in change.items() if field in valid})
        row.update(season.metrics(row))
        row["RecordKey"] = r["RecordKey"]
        _insert(conn, "ScoutRecords", row)
    review.refresh(conn, event)

    # Pit data belongs to the team, so the newest entry from any event this season is the one shown
    conn.execute("DELETE FROM PitRecords")
    for r in conn.execute("SELECT * FROM Records WHERE Kind='pit' AND EventCode LIKE ? ORDER BY Id", ("%d%%" % season.YEAR,)).fetchall():
        row = {"TeamNumber": r["Team"], "Comment": r["Comment"]}
        row.update(flatten(season.PIT_FORM, json.loads(r["Answers"])))
        _insert(conn, "PitRecords", row)

    for team in conn.execute("SELECT Team FROM Records WHERE EventCode=? UNION SELECT Team FROM ScoutRecords WHERE EventCode=?", (event, event)).fetchall():
        _add_team(conn, event, team["Team"])


def add_teams(conn, event, teams):
    with conn:
        for team in teams:
            _add_team(conn, event, team)


def _add_team(conn, event, team):
    conn.execute("INSERT OR IGNORE INTO Teams (TeamNumber) VALUES (?)", (team,))
    conn.execute("INSERT OR IGNORE INTO Participation (TeamNumber, EventCode) VALUES (?,?)", (team, event))


# ---------------------------------------------------------------- Changes


def save_import(conn, season, imported, schedules=None, teams=None):
    """
    Replaces what was imported before for the events in this file, then returns lines describing the result.
    schedules: {event: {match number: {team number: robot position}}}
    teams: {event: the team numbers that are there}, which is used for matches that have no schedule
    """
    report = []
    batches = {}
    for record in imported.records:
        batches.setdefault((record["event"], record["kind"]), []).append(record)

    with conn:  # all of it is saved, or none of it
        for (event, kind), records in batches.items():
            before = conn.execute("SELECT COUNT(*) FROM Records WHERE EventCode=? AND Kind=?", (event, kind)).fetchone()[0]
            conn.execute("DELETE FROM Records WHERE EventCode=? AND Kind=?", (event, kind))
            schedule = (schedules or {}).get(event) or {}
            # When a team was entered twice in a match the last one saved is used, so save the
            # ones where the schedule says the team was in a different position first
            records.sort(key=lambda r: schedule.get(r["match"], {}).get(r["team"]) == r["robot"])
            attending = (teams or {}).get(event) or set()
            entries = collections.Counter(r["team"] for r in records)
            keys, seen, positions = set(), {}, {}
            for r in records:
                base = key = "|".join(str(r[f]) for f in ("kind", "event", "match", "team", "robot", "scouter"))
                copy = 1
                while key in keys:
                    copy += 1
                    key = "%s#%d" % (base, copy)
                keys.add(key)

                flag = 0
                if kind == "match":
                    robots = schedule.get(r["match"], {})
                    if robots and r["team"] not in robots:
                        flag = 1
                        report.append("line %d: flagged, team %d isn't in match %d%s" % (r["line"], r["team"], r["match"], _expected(robots, r)))
                    elif not robots and attending and r["team"] not in attending and entries[r["team"]] < 3:
                        flag = 1
                        report.append("line %d: flagged, team %d isn't at this event (match %d, %s)" % (r["line"], r["team"], r["match"], r["robot"]))
                    other = positions.setdefault((r["match"], r["robot"]), r)
                    if not robots and r["robot"] and other["team"] != r["team"]:
                        report.append(
                            "line %d: CHECK match %d %s. This line has team %d and line %d has team %d"
                            % (r["line"], r["match"], r["robot"], r["team"], other["line"], other["team"])
                        )
                    other = seen.get((r["match"], r["team"]))
                    if other:
                        hint = _expected(robots, other) if robots.get(r["team"], other["robot"]) != other["robot"] else ""
                        report.append(
                            "line %d: not used, team %d in match %d was also entered on line %d (%s %s, %s %s)%s"
                            % (other["line"], r["team"], r["match"], r["line"], other["scouter"], other["robot"], r["scouter"], r["robot"], hint)
                        )
                    seen[r["match"], r["team"]] = r
                conn.execute(
                    "INSERT INTO Records (RecordKey, Kind, Form, EventCode, Match, Team, Robot, Scouter, Comment, Flag, Answers) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (key, kind, r["form"], event, r["match"], r["team"], r["robot"], r["scouter"], r["comment"], flag, json.dumps(r["answers"])),
                )
            conn.execute("INSERT OR IGNORE INTO Events (EventCode, Name) VALUES (?,?)", (event, event))
            rebuild(conn, season, event)
            if kind == "match" and attending and not schedule:
                for team in sorted(t for t, count in entries.items() if t not in attending and count >= 3):
                    report.append("team %d isn't on the saved team list, but has %d matches so they were kept" % (team, entries[team]))
            report.append("%s: %d %s records saved (there were %d before)" % (event, len(records), kind, before))
            held = conn.execute("SELECT COUNT(*) FROM ScoutRecords WHERE EventCode=? AND Flag=?", (event, review.OFF)).fetchone()[0]
            if kind == "match" and held:
                report.append("%s: %d records don't count yet, because the alliance's score is far from the official one. See Check records on the website" % (event, held))
            if len(records) < before:
                report.append("CHECK: that is fewer than before. Was this an older file?")
            lost = conn.execute(
                "SELECT COUNT(DISTINCT RecordKey) FROM Corrections WHERE EventCode=? AND RecordKey LIKE ? AND RecordKey NOT IN (SELECT RecordKey FROM Records)",
                (event, kind + "|%"),
            ).fetchone()[0]
            if lost:
                report.append("%s: %d corrected records are no longer in the file, so those corrections have no effect" % (event, lost))
    return ["line %d: %s" % p for p in imported.problems] + report


def _expected(robots, record):
    """Says which team the schedule has in the position the scout entered"""
    teams = [team for team, position in robots.items() if position == record["robot"]]
    return ". %s was %d" % (record["robot"], teams[0]) if teams else ""


def correct(conn, season, key, changes):
    """Records changes made on the website to one record"""
    record = conn.execute("SELECT EventCode FROM Records WHERE RecordKey=?", (key,)).fetchone()
    if record is None:
        raise KeyError(key)
    with conn:
        for field, value in changes.items():
            conn.execute(
                "INSERT INTO Corrections VALUES (?,?,?,?,?,?)",
                (uuid.uuid4().hex, record["EventCode"], key, field, value, time.time()),
            )
        rebuild(conn, season, record["EventCode"])


def export(conn, event):
    """Everything another PiScout server needs to match this one for an event"""
    return {
        "event": event,
        "records": [dict(r) for r in conn.execute("SELECT * FROM Records WHERE EventCode=? ORDER BY Id", (event,))],
        "corrections": [dict(r) for r in conn.execute("SELECT * FROM Corrections WHERE EventCode=?", (event,))],
    }


def sync(conn, season, bundle):
    """Takes in an export. Safe to repeat. Corrections made on this server are kept."""
    event = bundle["event"]
    if not event.startswith(str(season.YEAR)):
        raise ValueError("This server is set up for %d, so it can't take %s. Update event.py on it first." % (season.YEAR, event))
    if not bundle["records"]:
        raise ValueError("There are no records for %s to upload" % event)
    names = ["RecordKey", "Kind", "Form", "EventCode", "Match", "Team", "Robot", "Scouter", "Comment", "Flag", "Answers"]
    with conn:
        conn.execute("DELETE FROM Records WHERE EventCode=?", (event,))
        for r in bundle["records"]:
            conn.execute("INSERT INTO Records (%s) VALUES (%s)" % (",".join(names), ",".join("?" * len(names))), [r[n] for n in names])
        for c in bundle["corrections"]:
            conn.execute("INSERT OR IGNORE INTO Corrections VALUES (?,?,?,?,?,?)", [c[n] for n in ("Id", "EventCode", "RecordKey", "Field", "Value", "Time")])
        conn.execute("INSERT OR IGNORE INTO Events (EventCode, Name) VALUES (?,?)", (event, event))
        rebuild(conn, season, event)
    return len(bundle["records"])
