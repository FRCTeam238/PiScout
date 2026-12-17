"""Every statistic about a team is worked out here, from the match records that aren't flagged.

Season files define what can be measured (see metrics() in seasons/). This file only
summarizes those values, so nothing here should need to change for a new game.
"""

RECENT = 3  # matches used for Trends
SEASON = 6  # matches used when looking across events


def records(conn, event="", team=""):
    """Match records that aren't flagged, oldest first: {team: [record, ...]}. Highest team number first."""
    where, values = ["ScoutRecords.Flag=0"], []
    if event:
        where.append("ScoutRecords.EventCode=?")
        values.append(event)
    if team:
        where.append("ScoutRecords.Team=?")
        values.append(int(team))
    rows = conn.execute(
        # An event without dates hasn't been looked up yet, so it's the newest
        "SELECT ScoutRecords.* FROM ScoutRecords LEFT JOIN Events ON ScoutRecords.EventCode=Events.EventCode WHERE %s "
        "ORDER BY Team DESC, COALESCE(EndDate, '9999'), ScoutRecords.EventCode, Match" % " AND ".join(where),
        values,
    )
    names = [column[0] for column in rows.description]
    found = {}
    for row in rows:
        row = dict(zip(names, row))
        found.setdefault(row["Team"], []).append(row)
    return found


def mean(values):
    return sum(values) / len(values)


def averages(rows, fields):
    return {f: mean([r[f] for r in rows]) for f in fields}


def summary(conn, fields, event="", team="", mode="Averages"):
    """
    One row per team, highest team number first. Teams with nothing to show are left out.
    Averages:   average of all matches at the event
    NoDefense:  average of matches where the team didn't play defense
    Trends:     how much better the last few matches were than the team's average
    Variance:   how much better the best match was than the team's average
    Season:     the same as Averages. The pages leave the event out to look across events
    """
    result = []
    fields = [f for f in fields if f != "Team"]
    for number, rows in records(conn, event, team).items():
        if not event:
            rows = rows[-SEASON:]
        if mode == "NoDefense":
            rows = [r for r in rows if not r["Defense"]]
            if not rows:
                continue
        values = averages(rows, fields)
        if mode == "Trends":
            recent = averages(rows[-RECENT:], fields)
            values = {f: recent[f] - values[f] for f in fields}
        elif mode == "Variance":
            values = {f: max(r[f] for r in rows) - values[f] for f in fields}
        result.append({"Team": number, **{f: round(value, 2) for f, value in values.items()}})
    return result


def quantile(values, part):
    """The value that this part (0 to 1) of the values are at or below"""
    values = sorted(values)
    place = (len(values) - 1) * part
    low = int(place)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (place - low)


def spread(rows, field):
    """How consistent a team is at one thing. The middle half of its matches are between low and high."""
    values = [r[field] for r in rows]
    return {
        "matches": len(values),
        "worst": min(values),
        "low": round(quantile(values, 0.25), 2),
        "median": round(quantile(values, 0.5), 2),
        "high": round(quantile(values, 0.75), 2),
        "best": max(values),
        "average": round(mean(values), 2),
        "recent": round(mean(values[-RECENT:]), 2),
    }


def scores(rows, weights):
    """
    Combines several statistics into one score from 0 to 100 for each team: {team: score}.
    rows: one per team, from summary(). weights: {field: how much it matters}. A negative weight means less is better.
    Each statistic is first scaled so the event's lowest team gets 0 and its highest gets 1.
    """
    weights = {f: w for f, w in weights.items() if w and rows and f in rows[0]}
    total = sum(abs(w) for w in weights.values())
    if not total:
        return {}
    ranges = {f: (min(r[f] for r in rows), max(r[f] for r in rows)) for f in weights}
    found = {}
    for row in rows:
        score = 0
        for field, weight in weights.items():
            low, high = ranges[field]
            part = (row[field] - low) / (high - low) if high > low else 0
            score += weight * part if weight > 0 else -weight * (1 - part)
        found[row["Team"]] = round(100 * score / total, 1)
    return found
