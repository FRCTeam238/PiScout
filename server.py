import cherrypy
import html
import sqlite3 as sql
import os
import json
import math
import threading

import server
from event import CURRENT_EVENT
import gamespecific as game
import metrics
import analysis
import picklists
import scoutforms
import store
import serverinfo
import tba
import sys
import re
from genshi.template import TemplateLoader
import proprietary as prop

localInstance = False
loader = TemplateLoader(
    os.path.join(os.path.dirname(__file__), "web/templates"), auto_reload=True
)


class ScoutServer(picklists.PicklistPages, analysis.AnalysisPages):
    # Make sure that database for current event exists on startup
    def __init__(self):
        self.database_exists()

    # Home page
    @cherrypy.expose
    def index(self, m="", e=""):
        # Add auth value to session if not present
        sessionCheck()
        # Handle event selection. When the event is changed, a POST request is sent here.
        if e != "":
            cherrypy.session["event"] = e

        # Handle mode selection. When the mode is changed, a POST request is sent here.
        if m != "":
            cherrypy.session["mode"] = m

        # Go back to the page it was changed on
        if (e or m) and "Referer" in cherrypy.request.headers:
            raise cherrypy.HTTPRedirect(cherrypy.request.headers["Referer"])

        data = getAggregateData(Event=getEvent())
        if cherrypy.session["mode"] == "Season":
            conn = sql.connect(self.datapath())
            conn.row_factory = sql.Row
            teams = (
                conn.cursor()
                    .execute(
                    "SELECT DISTINCT TeamNumber from Participation WHERE EventCode=?",
                    (getEvent(),),
                )
                    .fetchall()
            )
            here = {team[0] for team in teams}
            data = [row for row in getAggregateData(Mode="Season") if row["Team"] in here]

        return render(
            "index.xhtml", "Home",
            columns={**game.DISPLAY_FIELDS, **game.HIDDEN_DISPLAY_FIELDS},
            data=data,
        )

    # Shows the login form, and goes back to the page the person came from once they're logged in
    @cherrypy.expose()
    def login(self, auth="", back=""):
        sessionCheck()
        if auth and auth in (serverinfo.AUTH, serverinfo.ADMIN):
            cherrypy.session["auth"] = serverinfo.AUTH
            cherrypy.session["admin"] = serverinfo.ADMIN if auth == serverinfo.ADMIN else ""
            raise cherrypy.HTTPRedirect(localPath(back))
        if not back:
            back = cherrypy.request.headers.get("Referer", "")
        return render("login.xhtml", "Log in", failed=bool(auth), back=localPath(back))

    @cherrypy.expose()
    def logout(self):
        if cherrypy.request.method == "POST":
            cherrypy.session["auth"] = ""
            cherrypy.session["admin"] = ""
        raise cherrypy.HTTPRedirect("/")

    # Show a detailed summary for a given team
    @cherrypy.expose()
    def team(self, n="238"):
        sessionCheck()
        if not n.isdigit():
            raise cherrypy.HTTPRedirect("/")

        # Grab team data
        conn = sql.connect(self.datapath())
        conn.row_factory = sql.Row
        cursor = conn.cursor()
        entries = cursor.execute(
            "SELECT RecordKey AS rowid,* FROM ScoutRecords WHERE Team=? AND EventCode=? ORDER BY Match ASC",
            (n, getEvent()),
        ).fetchall()
        sql_averages = getAggregateData(Team=n, Event=getEvent())
        commentsRow = cursor.execute(
            "SELECT Comments FROM Teams WHERE TeamNumber=?", (n,)
        ).fetchone()
        if commentsRow is not None and commentsRow[0] is not None:
            comments = convertStringToArray(commentsRow[0])
        else:
            comments = []
        sqlCommand = "SELECT "
        for key in game.PIT_SCOUT_FIELDS:
            sqlCommand += key + ", "
        sqlCommand += "Comment FROM PitRecords WHERE TeamNumber=?"
        sql_pit = cursor.execute(sqlCommand, (n,)).fetchall()
        assert len(sql_averages) < 2  # ensure there aren't two entries for one team
        assert len(sql_pit) < 2
        if len(sql_averages):
            averages = sql_averages[0]
        else:
            averages = None  # not scouted here yet
        if len(sql_pit):
            pit_dict = {key: game.pitValue(key, sql_pit[0][key]) for key in game.PIT_SCOUT_FIELDS}
            if sql_pit[0]["Comment"]:
                comments = ["Pit: " + sql_pit[0]["Comment"]] + comments
        else:
            pit_dict = 0

        # If we have less than 4 entries, see if we can grab data from a previous event
        lastEvent = 0
        oldAverages = []
        if len(entries) < 3:
            seasonEntries = cursor.execute(
                "SELECT rowid,* FROM ScoutRecords WHERE Team=? ORDER BY Match DESC",
                (n,),
            ).fetchall()
            if len(seasonEntries) >= 3:
                oldAverages = getAggregateData(Team=n)[0]

        conn.close()

        # Clear out comments if not logged in
        if not checkAuth(False):
            comments = []

        dataset = []
        tableData = []
        for e in entries:
            # Generate chart data and table text for this match entry
            dp = game.generateChartData(e)
            text = game.generateTeamText(e)
            tableEntry = {}
            tableEntry["Match"] = e["Match"]
            tableEntry["Text"] = text
            tableEntry["Comment"] = e["Comment"]
            tableEntry["Flag"] = e["Flag"]
            tableEntry["Key"] = e["RecordKey"]
            tableData.append(tableEntry)
            for key, val in dp.items():
                dp[key] = round(val, 2)
            if not e["Flag"]:
                dataset.append(
                    dp
                )  # add it to dataset, which is an array of data that is fed into the graphs
        # dataset.reverse()  # reverse data so that graph is in the correct order

        image_url = tba.photo(n, game.season.YEAR)

        if checkAuth(False):
            columns = {**game.DISPLAY_FIELDS, **game.HIDDEN_DISPLAY_FIELDS}
        else:
            columns = game.DISPLAY_FIELDS

        return render(
            "team.xhtml", "Team " + n,
            team=int(n),
            chartData=analysis.json_text(dataset),
            chartLines=analysis.json_text([{"field": f, "title": analysis.pretty(f), "color": i} for i, f in enumerate(CHART_LINES)]),
            image=image_url,
            old_averages=oldAverages,
            pitColumns=game.PIT_SCOUT_FIELDS,
            pitScout=pit_dict,
            columns=columns,
            averages=averages,
            comments=comments,
            matches=tableData,
        )

    # Called to toggle flag on a data entry. Also does a recalc to add/remove entry from stats
    @cherrypy.expose()
    def flag(self, num="", match="", flagval=0):
        sessionCheck()
        if not checkAuth(True):
            raise cherrypy.HTTPError(
                401, "Not authorized to flag match data. Please log in and try again"
            )
        if not (num.isdigit() and match.isdigit()):
            raise cherrypy.HTTPError(400, "Team and match must be numeric")
        conn = sql.connect(self.datapath())
        conn.row_factory = sql.Row
        cursor = conn.cursor()
        record = cursor.execute(
            "SELECT RecordKey FROM ScoutRecords WHERE Team=? AND Match=? AND EventCode=?",
            (num, match, getEvent()),
        ).fetchone()
        if record:
            store.correct(conn, game.season, record["RecordKey"], {"Flag": int(not int(flagval))})
        conn.close()
        return ""

    # Input interface to choose teams to compare
    @cherrypy.expose()
    def compareTeams(self):
        sessionCheck()
        return render("compareTeams.xhtml", "Compare teams")
        page = tmpl.generate(session=cherrypy.session, events=events)
        return page.render("html", doctype="html")

    # Input interface to choose alliances to compare
    @cherrypy.expose
    def compareAlliances(self):
        sessionCheck()
        return render("compareAlliances.xhtml", "Compare alliances")
        page = tmpl.generate(session=cherrypy.session, events=events)
        return page.render("html", doctype="html")

    # Output for team comparison
    @cherrypy.expose()
    def teams(self, n1="", n2="", n3="", n4="", stat1="", stat2=""):
        sessionCheck()
        nums = [n1, n2, n3, n4]
        nums = [i.strip() for i in nums if i.strip()]
        if not all(i.isdigit() for i in nums):
            raise cherrypy.HTTPError(400, "You fool! Enter NUMBERS, not letters.")
        nums = list(dict.fromkeys(str(int(i)) for i in nums))  # the same team twice would be drawn twice
        if stat2 == "none":
            stat2 = ""
        if not stat1:
            stat1 = CHART_LINES[0]
        if stat1 not in CHART_LINES or (stat2 and stat2 not in CHART_LINES):
            raise cherrypy.HTTPError(400, "That statistic isn't available on this chart")

        conn = sql.connect(self.datapath())
        conn.row_factory = sql.Row
        cursor = conn.cursor()

        stats_data = []
        # Grab data for each team, and generate a statbox
        for index, n in enumerate(nums):
            average = getAggregateData(Team=n, Event=getEvent())
            assert len(average) < 2
            stats_data.append(average[0] if average else {})  # empty if it hasn't been scouted

        dataset = []
        # For each team, grab each match entry and generate chart data, then add them to the graph
        for idx, n in enumerate(nums):
            entries = cursor.execute(
                "SELECT * FROM ScoutRecords WHERE Team=? AND EventCode=? AND Flag=0 ORDER BY Match ASC",
                (n, getEvent()),
            ).fetchall()

            for index, e in enumerate(entries):
                dp = game.generateChartData(e)
                if len(dataset) <= index:
                    dataset.append({"match": index + 1})
                dataset[index]["team" + n + "stat1"] = round(dp[stat1], 2)
                if stat2:
                    dataset[index]["team" + n + "stat2"] = round(dp[stat2], 2)

        conn.close()
        # A team keeps its color, and its second statistic is dashed
        lines = [
            {"field": "team%sstat%d" % (n, i), "title": "Team %s %s" % (n, analysis.pretty(stat)), "color": idx, "dashed": i == 2}
            for i, stat in ((1, stat1), (2, stat2)) if stat
            for idx, n in enumerate(nums)
        ]
        return render(
            "teams.xhtml", "Compare teams",
            chartData=analysis.json_text(dataset),
            chartLines=analysis.json_text(lines),
            columns=game.DISPLAY_FIELDS,
            chartColumns=CHART_LINES,
            stat1=stat1,
            stat2=stat2,
            teams=nums,
            stat_data=stats_data,
        )

    # Output for alliance comparison
    @cherrypy.expose()
    def alliances(self, b1="", b2="", b3="", r1="", r2="", r3="", level="", match=""):
        sessionCheck()
        if level == "":
            level = "quals"
        numsBlue = [b1, b2, b3]
        numsRed = [r1, r2, r3]
        numsBlue, numsRed = [n.strip() for n in numsBlue], [n.strip() for n in numsRed]
        if not all(n.isdigit() for n in numsBlue + numsRed):
            raise cherrypy.HTTPError(400, "Enter six valid team numbers!")
        blueData = self.allianceData(numsBlue)
        redData = self.allianceData(numsRed)

        # Predict scores
        predict = game.predictor(getEvent())
        blue_score = predict(numsBlue)["score"]
        red_score = predict(numsRed)["score"]
        blue_score = int(blue_score)
        red_score = int(red_score)

        # Calculate win probability. Currently uses regression from 2016 data, this should be updated
        prob_red = 1 / (1 + math.e ** (-0.08099 * (red_score - blue_score)))
        red_win = round(prob_red * 100, 1)
        return render(
            "alliances.xhtml", "Match " + match if match else "Compare alliances",
            alliances=[
                {"color": "blue", "score": blue_score, "win": round(100 - red_win, 1), "teams": blueData},
                {"color": "red", "score": red_score, "win": red_win, "teams": redData},
            ],
            columns=[c for c in game.DISPLAY_FIELDS if c != "Team"],
            pitColumns=game.PIT_DISPLAY_FIELDS,
        )

    # What the alliance comparison shows for each team. A team that hasn't been scouted has no stats
    def allianceData(self, numbers):
        conn = sql.connect(self.datapath())
        found = []
        for n in numbers:
            count = "SELECT COUNT(*) FROM ScoutRecords WHERE Team=?"
            here = conn.execute(count + " AND EventCode=?", (n, getEvent())).fetchone()[0]
            # With few matches here, its matches at other events say more
            earlier = here < 3 and conn.execute(count, (n,)).fetchone()[0] >= 3
            average = getAggregateData(Team=n, Mode="Averages") if earlier else []
            if not average:
                earlier = False
                average = getAggregateData(Team=n, Event=getEvent(), Mode="Averages")
            found.append({"team": int(n), "stats": average[0] if average else {}, "earlier": earlier, "pit": getPitDisplayData(n)})
        conn.close()
        return found

    # Lists schedule data from TBA
    @cherrypy.expose()
    def matches(self, n=""):
        sessionCheck()

        # Get match data
        m = tba.matches(getEvent())

        # assign weights, so we can sort the matches
        for match in m:
            match["value"] = match["match_number"]
            type = match["comp_level"]
            if type == "qf":
                match["value"] += 1000
            elif type == "sf":
                match["value"] += 2000
            elif type == "f":
                match["value"] += 3000

        m = sorted(m, key=lambda k: k["value"])
        predict = game.predictor(getEvent())

        # For each match, generate a row in the table
        for match in m:
            level = "quals"
            if match["comp_level"] != "qm":
                match["num"] = (
                        match["comp_level"].upper()
                        + str(match["set_number"])
                        + "_"
                        + str(match["match_number"])
                )
                level = "playoffs"
            else:
                match["num"] = match["match_number"]
            blueTeams = [
                match["alliances"]["blue"]["team_keys"][0][3:],
                match["alliances"]["blue"]["team_keys"][1][3:],
                match["alliances"]["blue"]["team_keys"][2][3:],
            ]
            match["bluePredict"] = predict(blueTeams)
            redTeams = [
                match["alliances"]["red"]["team_keys"][0][3:],
                match["alliances"]["red"]["team_keys"][1][3:],
                match["alliances"]["red"]["team_keys"][2][3:],
            ]
            match["redPredict"] = predict(redTeams)
            match["teams"] = [("blue", int(t) if t.isdigit() else t) for t in blueTeams] + [("red", int(t) if t.isdigit() else t) for t in redTeams]

        return render("matches.xhtml", "Matches", matches=m, n=n)

    # Used by the comment box on the team page
    @cherrypy.expose()
    def submit(self, team="", comment=""):
        conn = sql.connect(self.datapath())
        conn.row_factory = sql.Row
        cursor = conn.cursor()

        # If team is defined, this should be a comment
        if team:
            if not comment:
                conn.close()
                raise cherrypy.HTTPRedirect("/team?n=" + str(team))
            if not checkAuth(False):
                conn.close()
                raise cherrypy.HTTPError(
                    401,
                    "Error: Not authorized to submit comments. Please login and try again",
                )
            comments = cursor.execute(
                "SELECT Comments FROM Teams WHERE TeamNumber=?", (team,)
            ).fetchone()
            if comments is None:
                cursor.execute("INSERT INTO Teams (TeamNumber, Comments) VALUES (?,?)", (team, comment))
            elif comments[0] is None:
                cursor.execute(
                    "UPDATE Teams SET Comments=? WHERE TeamNumber=?", (comment, team)
                )
            else:
                existing = convertStringToArray(comments[0])
                existing.append(comment)
                cursor.execute(
                    "UPDATE Teams SET Comments=? WHERE TeamNumber=?",
                    (convertArrayToString(existing), team),
                )
            conn.commit()
            conn.close()
            raise cherrypy.HTTPRedirect("/team?n=" + str(team))

        conn.close()
        raise cherrypy.HTTPError(400, "No team was given")

    # Used by piscout.py to load a CSV file. Returns a description of what happened
    @cherrypy.expose()
    def importCSV(self, auth="", file=None):
        if auth != serverinfo.AUTH:
            raise cherrypy.HTTPError(401, "Error: Not authorized to submit match data")
        cherrypy.response.headers["Content-Type"] = "text/plain;charset=utf-8"
        data = file.file.read()
        try:
            schedule = scoutforms.read_schedule(data)
            if schedule:
                tba.save_schedule(CURRENT_EVENT, schedule)
                return "%s: schedule saved with %d matches. Load the match data again to check it against this." % (CURRENT_EVENT, len(schedule))
            imported = scoutforms.read(data, game.season.FORMS, CURRENT_EVENT, game.season.YEAR)
        except scoutforms.FormError as e:
            return "NOT IMPORTED, nothing was changed. " + str(e)
        found = {r["event"] for r in imported.records}
        schedules = {e: tba.schedule(e) for e in found}
        teams = {e: tba.teams(e) for e in found}
        conn = store.connect(self.datapath())
        try:
            report = store.save_import(conn, game.season, imported, schedules, teams)
            self.getEventDetails(conn)
        finally:
            conn.close()
        return "\n".join(report)

    # Used by upload.py to copy events from the local server to the remote one. Gives a list of them all if no event is named
    @cherrypy.expose()
    def export(self, auth="", event=""):
        if auth != serverinfo.AUTH:
            raise cherrypy.HTTPError(401, "Error: Not authorized to export match data")
        conn = store.connect(self.datapath())
        try:
            if event:
                return json.dumps(store.export(conn, event)).encode("utf-8")
            events = [r["EventCode"] for r in conn.execute("SELECT DISTINCT EventCode FROM Records ORDER BY EventCode")]
            return json.dumps([store.export(conn, e) for e in events]).encode("utf-8")
        finally:
            conn.close()

    @cherrypy.expose()
    def sync(self, auth="", file=None):
        if auth != serverinfo.AUTH:
            raise cherrypy.HTTPError(401, "Error: Not authorized to submit match data")
        conn = store.connect(self.datapath())
        try:
            count = store.sync(conn, game.season, json.loads(file.file.read()))
            self.getEventDetails(conn)
        except ValueError as e:
            cherrypy.response.status = 400
            return str(e)
        finally:
            conn.close()
        return "%d records uploaded" % count

    # page fo deleting match data
    @cherrypy.expose()
    def delete(self, key="", auth="", **params):
        sessionCheck()
        if not checkAuth(False):
            if not auth == serverinfo.AUTH:
                raise cherrypy.HTTPError(
                    401, "Not authorized to delete match data. Please log in and try again"
                )
        conn = store.connect(self.datapath())
        try:
            store.correct(conn, game.season, key, {store.DELETED: 1})
        except KeyError:
            raise cherrypy.HTTPError(404, "That record no longer exists")
        finally:
            conn.close()

    # Page for editing match data
    @cherrypy.expose()
    def edit(self, key="", auth="", **params):
        sessionCheck()
        conn = sql.connect(self.datapath())
        conn.row_factory = sql.Row
        cursor = conn.cursor()

        if not checkAuth(False):
            if not auth == serverinfo.AUTH:
                raise cherrypy.HTTPError(
                    401, "Not authorized to edit match data. Please log in and try again"
                )

        saved = False
        # If there is data, this is a post and data should be used to update the entry
        if params:
            current = cursor.execute("SELECT * FROM ScoutRecords WHERE RecordKey=?", (key,)).fetchone()
            if current is None:
                raise cherrypy.HTTPError(404, "That record no longer exists")
            changes = {}
            for name, value in params.items():
                if name not in game.SCOUT_FIELDS:
                    raise cherrypy.HTTPError(400, "Unknown field " + name)
                if name in game.NUMERIC_FIELDS:
                    try:
                        value = float(value or 0)
                    except ValueError:
                        raise cherrypy.HTTPError(400, name + " must be a number")
                    value = int(value) if value == int(value) else value
                elif name in game.SCOUT_CHOICES and value and value not in game.SCOUT_CHOICES[name]:
                    raise cherrypy.HTTPError(400, "%s can't be %s" % (name, value))
                if value != current[name]:
                    changes[name] = value
            if changes:
                store.correct(conn, game.season, key, changes)
            saved = True
        conn.close()

        # Grab all match data entries from the event, with flagged entries first, then sorted by team, then match
        conn = sql.connect(self.datapath())
        conn.row_factory = sql.Row
        cursor = conn.cursor()
        entries = cursor.execute(
            "SELECT RecordKey AS rowid,* from ScoutRecords WHERE EventCode=? ORDER BY flag DESC, Team ASC, Match ASC",
            (getEvent(),),
        ).fetchall()

        if not entries:
            conn.close()
            raise cherrypy.HTTPError(404, "There is no match data for this event yet")
        if key not in [e["rowid"] for e in entries]:
            key = entries[0]["rowid"]

        # Grab the currently selected entry
        entry = cursor.execute(
            "SELECT RecordKey AS rowid,* from ScoutRecords WHERE RecordKey=?", (key,)
        ).fetchone()
        conn.close()

        return render(
            "edit.xhtml", "Edit",
            entries=entries,
            entry=entry,
            saved=saved,
            scout_fields=game.SCOUT_FIELDS,
            choices=game.SCOUT_CHOICES,
            numeric=game.NUMERIC_FIELDS,
        )

    # Page to show current rankings, and predict final rankings
    @cherrypy.expose()
    def rankings(self):
        sessionCheck()
        self.database_exists()
        rankings = {}

        # Without a connection these are the last ones saved. With only a schedule, every match is predicted
        m = tba.matches(getEvent())
        if not m:
            raise cherrypy.HTTPError(
                503, "There is no match schedule for this event yet. It is saved the first time PiScout has internet after it's published."
            )

        # Process current rankings into dict
        for item in tba.rankings(getEvent()):
            rankings[item["team_key"][3:]] = {
                "rp": round(item["sort_orders"][0] * item["matches_played"], 0),
                "matchScore": round(item["sort_orders"][1] * item["matches_played"], 0),
                "currentRP": round(item["sort_orders"][0] * item["matches_played"], 0),
                "currentMatchScore": round(
                    item["sort_orders"][1] * item["matches_played"], 0
                ),
            }

        # Iterate through all matches
        predict = game.predictor(getEvent())
        for match in m:
            if match["comp_level"] == "qm":
                # Un-played matches show a score of -1. Predict the outcome
                if match["alliances"]["blue"]["score"] == -1:
                    blueTeams = [
                        match["alliances"]["blue"]["team_keys"][0][3:],
                        match["alliances"]["blue"]["team_keys"][1][3:],
                        match["alliances"]["blue"]["team_keys"][2][3:],
                    ]
                    blueResult = predict(blueTeams)
                    blueRP = blueResult["RP1"] + blueResult["RP2"] + blueResult["RP3"]
                    redTeams = [
                        match["alliances"]["red"]["team_keys"][0][3:],
                        match["alliances"]["red"]["team_keys"][1][3:],
                        match["alliances"]["red"]["team_keys"][2][3:],
                    ]
                    redResult = predict(redTeams)
                    redRP = redResult["RP1"] + redResult["RP2"] + redResult["RP3"]
                    if blueResult["score"] > redResult["score"]:
                        blueRP += game.season.WIN_RP
                    elif redResult["score"] > blueResult["score"]:
                        redRP += game.season.WIN_RP
                    else:
                        redRP += game.season.TIE_RP
                        blueRP += game.season.TIE_RP
                    for team in blueTeams:
                        if team not in rankings:
                            rankings[team] = {
                                "rp": 0,
                                "matchScore": 0,
                                "currentRP": 0,
                                "currentMatchScore": 0,
                            }
                        rankings[team]["rp"] += blueRP
                        rankings[team]["matchScore"] += blueResult["score"]
                    for team in redTeams:
                        if team not in rankings:
                            rankings[team] = {
                                "rp": 0,
                                "matchScore": 0,
                                "currentRP": 0,
                                "currentMatchScore": 0,
                            }
                        rankings[team]["rp"] += redRP
                        rankings[team]["matchScore"] += redResult["score"]

        # Sort rankings, then output into table
        sorted_rankings = sorted(
            rankings.items(),
            key=keyFromItem(lambda k, v: (v["rp"], v["matchScore"])),
            reverse=True,
        )
        return render("rankings.xhtml", "Rankings", rankings=sorted_rankings)

    # Return the path to the database for this event
    def datapath(self):
        return datapath

    # Return the selected event
    def getevent(self):
        if "event" not in cherrypy.session:
            cherrypy.session["event"] = CURRENT_EVENT
        return cherrypy.session["event"]

    def database_exists(self):
        conn = store.connect(datapath)
        store.setup(conn, game.season)
        conn.execute("INSERT OR IGNORE INTO Events (EventCode, Name) VALUES (?,?)", (CURRENT_EVENT, CURRENT_EVENT))
        conn.commit()
        conn.close()

    # Fill in the name and dates of events that were added by an import
    def getEventDetails(self, conn):
        for row in conn.execute("SELECT EventCode FROM Events WHERE EndDate IS NULL").fetchall():
            e = tba.details(row["EventCode"])
            if e:
                conn.execute(
                    "UPDATE Events SET Name=?, StartDate=?, EndDate=? WHERE EventCode=?",
                    (e["name"], e["start_date"], e["end_date"], row["EventCode"]),
                )
        conn.commit()

    # Adds what The Blue Alliance knows about the current event, so every team has a page before any are scouted
    def eventUpdated(self):
        conn = store.connect(self.datapath())
        try:
            self.getEventDetails(conn)
            store.add_teams(conn, CURRENT_EVENT, tba.teams(CURRENT_EVENT))
        finally:
            conn.close()
        # END OF CLASS


# Execution starts here
datapath = "scouting%d.db" % game.season.YEAR  # each season has its own, so old ones can be opened again


# Helper function used in rankings sorting
def keyFromItem(func):
    return lambda item: func(*item)


HOME_TEAM = 238  # highlighted in the tables
CHART_LINES = [f for f in game.CHART_FIELDS if f != "match"]

# What the statistics on the home, team and picklist pages show: the name, and what it means
MODES = {
    "Averages": ("Averages", "Average of every match at this event"),
    "NoDefense": ("No defense", "Average of the matches where the team didn't play defense"),
    "Trends": ("Trends", "How much better the last %d matches were than the team's average" % metrics.RECENT),
    "Variance": ("Variance", "How much better the best match was than the team's average"),
    "Season": ("Season", "Average of the latest %d matches at any event" % metrics.SEASON),
}


MODE_PAGES = ("index.xhtml", "team.xhtml", "teams.xhtml", "picklist.xhtml")  # the others always use averages


# Every page on the website, with what the header needs
def render(template, title, **values):
    conn = sql.connect(datapath)
    conn.row_factory = sql.Row
    events = conn.execute("SELECT * FROM Events ORDER BY StartDate").fetchall()
    conn.close()
    page = loader.load(template).generate(
        title=title,
        session=cherrypy.session,
        events=events,
        event_name=next((e["Name"] for e in events if e["EventCode"] == getEvent()), getEvent()),
        modes=MODES if template in MODE_PAGES else {},
        mode_text=MODES.get(getMode(), ("", ""))[1],
        home=HOME_TEAM,
        pretty=analysis.pretty,
        viewer=checkAuth(False),
        admin=checkAuth(True),
        local=server.localInstance,
        **values
    )
    return page.render("html", doctype="html")


# Shown instead of CherryPy's own error page. Scripts such as piscout.py only get the message
def errorPage(status, message, traceback, version):
    message = html.unescape(message)
    if "text/html" not in cherrypy.request.headers.get("Accept", ""):
        return html.escape(message)
    try:
        sessionCheck()
        return render("error.xhtml", "Something went wrong", status=status, message=message, details=html.unescape(traceback) if checkAuth(True) else "")
    except Exception:  # whatever broke the page can break this one too
        return "<h1>%s</h1><p>%s</p>" % (html.escape(status), html.escape(message))


# The part of an address after the server's name, so nobody can be sent to another website
def localPath(address):
    path = "/" + re.sub(r"^https?://[^/]*", "", address).lstrip("/\\")
    return "/" if path.startswith(("/login", "/logout")) else path


def sessionCheck():
    getMode()
    getEvent()


def checkAuth(AdminRequired):
    if "auth" not in cherrypy.session:
        if server.localInstance:
            cherrypy.session["auth"] = serverinfo.AUTH
            cherrypy.session["admin"] = serverinfo.ADMIN
            return True
        else:
            cherrypy.session["auth"] = ""
            cherrypy.session["admin"] = ""
            return False
    else:
        if AdminRequired:
            return cherrypy.session.get("admin") == serverinfo.ADMIN
        else:
            return cherrypy.session.get("auth") == serverinfo.AUTH


# Statistics for each team, as a list of dicts. Without an event, this is the team's latest matches at any event
def getAggregateData(Team="", Event="", Mode=""):
    conn = store.connect(datapath)
    try:
        return metrics.summary(conn, {**game.NUMERIC_FIELDS, **game.DISPLAY_FIELDS}, Event, Team, Mode or getMode())
    finally:
        conn.close()


def getPitDisplayData(team):
    conn = sql.connect(datapath)
    conn.row_factory = sql.Row
    cursor = conn.cursor()
    sqlCommand = "SELECT "
    for key in game.PIT_DISPLAY_FIELDS:
        sqlCommand += key + ", "
    sqlCommand = sqlCommand[:-2]
    sqlCommand += " FROM PitRecords WHERE TeamNumber=?"
    sql_pit = cursor.execute(sqlCommand, (team,)).fetchone()
    conn.close()
    retVal = dict(game.PIT_DISPLAY_FIELDS)
    if sql_pit:
        retVal = {key: game.pitValue(key, sql_pit[key]) for key in retVal}
    return retVal

def getMode():
    if "mode" not in cherrypy.session:
        cherrypy.session["mode"] = "Averages"
    return cherrypy.session["mode"]


def getEvent():
    if "event" not in cherrypy.session:
        cherrypy.session["event"] = CURRENT_EVENT
    return cherrypy.session["event"]


strSeparator = "__,__"


def convertArrayToString(array):
    str = ""
    for substring in array:
        str = str + substring + strSeparator
    str[: -1 * (len(strSeparator))]
    return str


def convertStringToArray(str):
    array = str.split(strSeparator)
    return array


# Configuration used for local instance of the server
localConf = {
    "/": {
        "error_page.default": errorPage,
        "tools.sessions.on": True,
        "tools.staticdir.root": os.path.abspath(os.getcwd()),
    },
    # Browsers check for a newer copy each time, so an update reaches phones that already have the page
    "/static": {"tools.staticdir.on": True, "tools.staticdir.dir": "./web/static", "tools.expires.on": True, "tools.expires.secs": 0, "tools.expires.force": True},
    "/favicon.ico": {
        "tools.staticfile.on": True,
        "tools.staticfile.filename": os.path.abspath(os.getcwd())
                                     + "./web/static/img/favicon.ico",
    },
    "global": {"server.socket_port": 8000},
}

# Configuration for remote instance of the server
remoteConf = {
    "/": {
        "error_page.default": errorPage,
        "tools.sessions.on": True,
        "tools.staticdir.root": os.path.abspath(os.getcwd()),
    },
    # Browsers check for a newer copy each time, so an update reaches phones that already have the page
    "/static": {"tools.staticdir.on": True, "tools.staticdir.dir": "./web/static", "tools.expires.on": True, "tools.expires.secs": 0, "tools.expires.force": True},
    "/favicon.ico": {
        "tools.staticfile.on": True,
        "tools.staticfile.filename": os.path.abspath(os.getcwd())
                                     + "./web/static/img/favicon.ico",
    },
    "global": {"server.socket_host": "0.0.0.0", "server.socket_port": 80},
}


def dict_factory(cursor, row):
    d = {}
    for idx, col in enumerate(cursor.description):
        d[col[0]] = row[idx]
    return d


def start(config):
    site = ScoutServer()
    threading.Thread(target=tba.keep_updated, args=(CURRENT_EVENT, site.eventUpdated), daemon=True).start()
    cherrypy.quickstart(site, "/", config)


def main():
    # Determine which config to launch based on command line args
    try:
        if len(sys.argv) > 1:
            if sys.argv[1] == "-local":
                print("Starting local server")
                server.localInstance = True
                start(localConf)
            else:
                print("Starting remote server")
                start(remoteConf)
        else:
            print("Starting remote server")
            start(remoteConf)
    except Exception as e:
        print("Fatal error: ", e.args)
        input("Press any key to exit")


if __name__ == "__main__":
    main()
