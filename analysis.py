"""Pages for studying an event: how consistent teams are, how two statistics relate, and how accurate the scouting is."""
import json
import re

import cherrypy

import gamespecific as game
import metrics
import store
import tba

MIN_SCOUT_MATCHES = 5  # fewer matches than this says nothing about a scout
WORST_SHOWN = 15

# Statistics that can be charted: the ones on the home page first
_OTHER = {"Match", "Team", "Flag"}
MAIN_STATS = [f for f in game.DISPLAY_FIELDS if f in game.NUMERIC_FIELDS and f not in _OTHER]
STATS = MAIN_STATS + [f for f in game.NUMERIC_FIELDS if f not in MAIN_STATS and f not in _OTHER]


def pretty(name):
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).capitalize()


def check_stat(name):
    if not isinstance(name, str) or name not in STATS:
        raise cherrypy.HTTPError(400, "Unknown statistic")
    return name


def json_text(value):
    """JSON for a data- attribute. Genshi escapes the quotes, < and & in it"""
    return json.dumps(value, separators=(",", ":"))


# ---------------------------------------------------------------- Consistency


def consistency_rows(found, stat):
    """One row per team from metrics.records(): where its matches fell for one statistic"""
    rows = []
    for team, matches in found.items():
        row = metrics.spread(matches, stat)
        row["team"] = int(team)
        row["width"] = round(row["high"] - row["low"], 2)
        rows.append(row)
    return sorted(rows, key=lambda r: -r["median"])


# ---------------------------------------------------------------- Scatter


def scatter_default(*wanted):
    """The statistics to start with: the wanted ones if they exist, else the first display statistics"""
    found = [f for f in wanted if f in STATS]
    for field in MAIN_STATS + STATS:
        if len(found) == 2:
            break
        if field not in found:
            found.append(field)
    return found[:2]


def medians(rows):
    return {a: round(metrics.quantile([r[a] for r in rows], 0.5), 2) if rows else 0 for a in "xy"}


def scatter_rows(conn, event, x, y, mode):
    fields = [x] if x == y else [x, y]
    if mode == "Season":  # looks across events, then keeps the teams that are here
        here = {r[0] for r in conn.execute("SELECT TeamNumber FROM Participation WHERE EventCode=?", (event,))}
        rows = [r for r in metrics.summary(conn, fields, mode="Season") if r["Team"] in here]
    else:
        rows = metrics.summary(conn, fields, event)
    return [{"team": int(r["Team"]), "x": r[x], "y": r[y]} for r in rows]


# ---------------------------------------------------------------- Accuracy


def official_score(breakdown):
    """An alliance's score without fouls and adjustments, which scouts can't see"""
    return breakdown["totalPoints"] - breakdown.get("foulPoints", 0) - breakdown.get("adjustPoints", 0)


def scout_name(initials):
    """Scouts type their initials in different ways ("JS", "Js", "jS ")"""
    return (initials or "").strip().upper()


def scouted_points(conn, event):
    """{(match, team): {points, key, scout}} for the records that aren't flagged"""
    rows = conn.execute(
        "SELECT s.Match, s.Team, s.Points, s.RecordKey, r.Scouter FROM ScoutRecords s "
        "LEFT JOIN Records r ON r.RecordKey=s.RecordKey WHERE s.EventCode=? AND s.Flag=0",
        (event,),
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
    for match in blue_alliance_matches:
        breakdown = match.get("score_breakdown")
        if match["comp_level"] != "qm" or not breakdown:
            continue
        for color in ("red", "blue"):
            alliance = match["alliances"][color]
            if alliance["score"] < 0 or color not in breakdown:
                continue
            official_count += 1
            teams = [int(k[3:]) for k in alliance["team_keys"] if k[3:].isdigit()]
            records = [scouted.get((match["match_number"], t)) for t in teams]
            if len(teams) != 3 or None in records:
                continue
            official = official_score(breakdown[color])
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


def headline(rows):
    """The numbers at the top of the page, or None if there is nothing to compare"""
    if not rows:
        return None
    return {
        "count": len(rows),
        "error": round(metrics.quantile([abs(r["difference"]) for r in rows], 0.5), 1),
        "lean": round(metrics.quantile([r["difference"] for r in rows], 0.5), 1),
        "over": round(100 * sum(r["difference"] > 0 for r in rows) / len(rows)),
        "under": round(100 * sum(r["difference"] < 0 for r in rows) / len(rows)),
    }


def scout_table(rows, minimum=MIN_SCOUT_MATCHES):
    """Each scout's average error over the alliances they were part of. The error is shared by all three scouts."""
    found = {}
    for row in rows:
        for scout in row["scouts"]:
            found.setdefault(scout, []).append(row["difference"])
    return [
        {"scout": s, "matches": len(d), "signed": round(metrics.mean(d), 1), "absolute": round(metrics.mean([abs(x) for x in d]), 1)}
        for s, d in sorted(found.items())
        if len(d) >= minimum
    ]


class AnalysisPages:
    def _open(self):
        """Everything every page needs: the database, the selected event and its name, and all events"""
        import server

        server.sessionCheck()
        conn = store.connect(server.datapath)
        event = server.getEvent()
        row = conn.execute("SELECT Name FROM Events WHERE EventCode=?", (event,)).fetchone()
        return conn, event, (row["Name"] if row else event)

    def _render(self, conn, template, **values):
        import server

        events = conn.execute("SELECT * FROM Events").fetchall()
        page = server.loader.load(template).generate(session=cherrypy.session, events=events, **values)
        return page.render("html", doctype="html")

    @cherrypy.expose()
    def consistency(self, stat="Points"):
        check_stat(stat)
        conn, event, name = self._open()
        try:
            rows = consistency_rows(metrics.records(conn, event), stat)
            return self._render(
                conn, "consistency.xhtml", eventName=name, stat=stat, main=MAIN_STATS, others=[s for s in STATS if s not in MAIN_STATS],
                pretty=pretty, rows=rows, recent=metrics.RECENT, chart=json_text({"rows": rows, "label": pretty(stat), "recent": metrics.RECENT}),
            )
        finally:
            conn.close()

    @cherrypy.expose()
    def scatter(self, x="", y="", mode="Averages"):
        if mode not in ("Averages", "Season"):
            raise cherrypy.HTTPError(400, "Unknown mode")
        default = scatter_default("TelePoints", "Defense")
        x, y = check_stat(x or default[0]), check_stat(y or default[1])
        conn, event, name = self._open()
        try:
            rows = scatter_rows(conn, event, x, y, mode)
            return self._render(
                conn, "scatter.xhtml", eventName=name, x=x, y=y, mode=mode, main=MAIN_STATS, others=[s for s in STATS if s not in MAIN_STATS],
                pretty=pretty, rows=rows, chart=json_text({"rows": rows, "x": pretty(x), "y": pretty(y), "medians": medians(rows)}),
            )
        finally:
            conn.close()

    @cherrypy.expose()
    def accuracy(self):
        import server

        if not server.checkAuth(False):  # it shows who scouted each match
            raise cherrypy.HTTPError(401, "Please log in to see scouting accuracy")
        conn, event, name = self._open()
        try:
            rows, official = compare(tba.matches(event), scouted_points(conn, event))
            worst = sorted(rows, key=lambda r: (-abs(r["difference"]), r["match"]))[:WORST_SHOWN]
            return self._render(
                conn, "accuracy.xhtml", eventName=name, official=official, head=headline(rows), worst=worst,
                scouts=scout_table(rows), minimum=MIN_SCOUT_MATCHES,
            )
        finally:
            conn.close()
