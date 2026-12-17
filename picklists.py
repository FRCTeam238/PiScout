"""Picklists: as many as you like for each event, each with its own ranking, notes and scoring weights.

They are made on the remote server, where everyone can reach them. The pit laptop keeps a copy to
look at (see copyPicklists in upload.py). A server with no remote server of its own can edit them.
"""
import json
import time
import uuid

import cherrypy

import gamespecific as game
import metrics
import serverinfo
import store
import tba

PICK, DNP, NONE = "Pick", "DNP", ""
NOTE_LENGTH = 200

# ---------------------------------------------------------------- Storage


def lists(conn, event):
    return conn.execute("SELECT * FROM Picklists WHERE EventCode=? AND Deleted=0 ORDER BY Created", (event,)).fetchall()


def create(conn, event, name):
    key, now = uuid.uuid4().hex, time.time()
    with conn:
        conn.execute("INSERT INTO Picklists VALUES (?,?,?,'{}',?,?,0)", (key, event, name, now, now))
    return key


def change(conn, key, **values):
    """Changes the Name, Weights or Deleted setting of a list"""
    with conn:
        for column, value in values.items():
            if column not in ("Name", "Weights", "Deleted"):
                raise ValueError(column)
            conn.execute("UPDATE Picklists SET %s=? WHERE Id=?" % column, (value, key))
        _touch(conn, key)


def _touch(conn, key):
    conn.execute("UPDATE Picklists SET Updated=? WHERE Id=?", (time.time(), key))


def ranked(conn, key, status):
    rows = conn.execute("SELECT Team FROM PicklistTeams WHERE ListId=? AND Status=? ORDER BY Rank", (key, status))
    return [row["Team"] for row in rows]


def notes(conn, key):
    return {row["Team"]: row["Note"] for row in conn.execute("SELECT Team, Note FROM PicklistTeams WHERE ListId=?", (key,))}


def move(conn, key, team, status, before=None):
    """Puts a team in one part of a list, above another team or at the end. Only this team moves, so people can edit together."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")  # nobody else can change the order until this is done
        conn.execute("INSERT OR IGNORE INTO PicklistTeams VALUES (?,?,'',0,'')", (key, team))
        order = [t for t in ranked(conn, key, status) if t != team]
        order.insert(order.index(before) if before in order else len(order), team)
        conn.execute("UPDATE PicklistTeams SET Status=? WHERE ListId=? AND Team=?", (status, key, team))
        for rank, number in enumerate(order, 1):
            conn.execute("UPDATE PicklistTeams SET Rank=? WHERE ListId=? AND Team=?", (rank, key, number))
        _touch(conn, key)


def annotate(conn, key, team, note):
    with conn:
        conn.execute("INSERT OR IGNORE INTO PicklistTeams VALUES (?,?,'',0,'')", (key, team))
        conn.execute("UPDATE PicklistTeams SET Note=? WHERE ListId=? AND Team=?", (note.strip()[:NOTE_LENGTH], key, team))
        _touch(conn, key)


def export(conn, event):
    """Every list for an event, including deleted ones so they're removed from copies too"""
    found = []
    for row in conn.execute("SELECT * FROM Picklists WHERE EventCode=? ORDER BY Created", (event,)).fetchall():
        teams = conn.execute("SELECT Team, Status, Rank, Note FROM PicklistTeams WHERE ListId=? ORDER BY Team", (row["Id"],))
        found.append({**dict(row), "teams": [dict(team) for team in teams]})
    return found


def replace(conn, bundle):
    """Takes in an export. Lists that were only ever on this server are left alone"""
    with conn:
        for item in bundle:
            names = ("Id", "EventCode", "Name", "Weights", "Created", "Updated", "Deleted")
            conn.execute("INSERT OR REPLACE INTO Picklists VALUES (?,?,?,?,?,?,?)", [item[n] for n in names])
            conn.execute("DELETE FROM PicklistTeams WHERE ListId=?", (item["Id"],))
            for team in item["teams"]:
                conn.execute("INSERT INTO PicklistTeams VALUES (?,?,?,?,?)", (item["Id"], team["Team"], team["Status"], team["Rank"], team["Note"]))


# ---------------------------------------------------------------- Pages


def _weightable():
    """The statistics that can count towards a score"""
    return [f for f in dict.fromkeys([*game.DISPLAY_FIELDS, *game.CHART_FIELDS]) if f not in ("Team", "match")]


def _editable():
    import server

    return server.checkAuth(True) and not (server.localInstance and serverinfo.SERVER)


class PicklistPages:
    @cherrypy.expose()
    def picklist(self, id=""):
        import server

        server.sessionCheck()
        if not server.checkAuth(False):
            raise cherrypy.HTTPError(401, "Not authorized to view picklists. Please log in and try again.")
        event = server.getEvent()
        conn = store.connect(server.datapath)
        try:
            found = lists(conn, event)
            current = next((row for row in found if row["Id"] == id), found[0] if found else None)
            parts, weights = {}, {}
            if current:
                weights = json.loads(current["Weights"])
                parts = self._parts(conn, current["Id"], event, weights)
            events = conn.execute("SELECT * FROM Events").fetchall()
        finally:
            conn.close()
        page = server.loader.load("picklist.xhtml").generate(
            session=cherrypy.session,
            events=events,
            lists=found,
            current=current,
            parts=parts,
            weights=weights,
            weightable=_weightable(),
            columns=[c for c in game.DISPLAY_FIELDS if c != "Team"],
            editable=_editable(),
            remote=serverinfo.SERVER if server.localInstance else "",
            changed=time.strftime("%a %b %d, %I:%M %p", time.localtime(current["Updated"])) if current else "",
            noteLength=NOTE_LENGTH,
        )
        return page.render("html", doctype="html")

    @staticmethod
    def _parts(conn, key, event, weights):
        """The rows in each part of the page: {status: [row, ...]}"""
        import server

        mode = server.getMode()
        averages = server.getAggregateData(Event=event, Mode="Averages")
        shown = averages if mode == "Averages" else server.getAggregateData(Event="" if mode == "Season" else event, Mode=mode)
        shown = {row["Team"]: row for row in shown}
        scores = metrics.scores(averages, weights)
        comments = notes(conn, key)
        picks, dnp = ranked(conn, key, PICK), ranked(conn, key, DNP)
        # Every team at the event is here even if it hasn't been scouted, but mistyped numbers aren't
        others = ({row["Team"] for row in averages} | tba.teams(event)) - set(picks) - set(dnp)
        first = next(c for c in game.DISPLAY_FIELDS if c != "Team")

        def order(team):
            return scores.get(team, -1), shown.get(team, {}).get(first, float("-inf"))

        return {
            status: [{"team": t, "note": comments.get(t, ""), "score": scores.get(t, ""), "stats": shown.get(t, {})} for t in teams]
            for status, teams in ((PICK, picks), (NONE, sorted(others, key=order, reverse=True)), (DNP, dnp))
        }

    def _edit(self, id, action):
        """Runs action(conn) if this person can edit the list. Returns when the list had changed before and after."""
        import server

        server.sessionCheck()
        if cherrypy.request.method != "POST":
            raise cherrypy.HTTPError(405)
        if not _editable():
            raise cherrypy.HTTPError(401, "Not authorized to edit picklists. Please log in as an admin and try again.")
        conn = store.connect(server.datapath)
        try:
            find = "SELECT Updated FROM Picklists WHERE Id=? AND Deleted=0"
            before = conn.execute(find, (id,)).fetchone()
            if before is None:
                raise cherrypy.HTTPError(404, "That picklist no longer exists")
            action(conn)
            after = conn.execute(find, (id,)).fetchone()
        finally:
            conn.close()
        cherrypy.response.headers["Content-Type"] = "application/json"
        return json.dumps({"before": repr(before["Updated"]), "after": repr(after["Updated"]) if after else ""}).encode()

    @cherrypy.expose()
    def picklistCreate(self, name=""):
        import server

        server.sessionCheck()
        if cherrypy.request.method != "POST" or not _editable():
            raise cherrypy.HTTPError(401, "Not authorized to edit picklists. Please log in as an admin and try again.")
        conn = store.connect(server.datapath)
        try:
            key = create(conn, server.getEvent(), name.strip()[:40] or "Picklist")
        finally:
            conn.close()
        raise cherrypy.HTTPRedirect("/picklist?id=" + key)

    @cherrypy.expose()
    def picklistRename(self, id="", name=""):
        return self._edit(id, lambda conn: change(conn, id, Name=name.strip()[:40] or "Picklist"))

    @cherrypy.expose()
    def picklistDelete(self, id=""):
        return self._edit(id, lambda conn: change(conn, id, Deleted=1))

    @cherrypy.expose()
    def picklistMove(self, id="", team="", status="", before=""):
        if not team.isdigit() or status not in (PICK, DNP, NONE):
            raise cherrypy.HTTPError(400)
        return self._edit(id, lambda conn: move(conn, id, int(team), status, int(before) if before.isdigit() else None))

    @cherrypy.expose()
    def picklistNote(self, id="", team="", note=""):
        if not team.isdigit():
            raise cherrypy.HTTPError(400)
        return self._edit(id, lambda conn: annotate(conn, id, int(team), note))

    @cherrypy.expose()
    def picklistWeights(self, id="", **values):
        weights = {}
        for field, value in values.items():
            try:
                weight = float(value or 0)
            except ValueError:
                raise cherrypy.HTTPError(400, field + " must be a number")
            if field not in _weightable() or abs(weight) > 1000:
                raise cherrypy.HTTPError(400, "Can't use %s for %s" % (value, field))
            if weight:
                weights[field] = weight
        return self._edit(id, lambda conn: change(conn, id, Weights=json.dumps(weights)))

    # When a list last changed, so open pages can tell that someone else edited it
    @cherrypy.expose()
    def picklistUpdated(self, id=""):
        import server

        server.sessionCheck()
        conn = store.connect(server.datapath)
        try:
            row = conn.execute("SELECT Updated FROM Picklists WHERE Id=? AND Deleted=0", (id,)).fetchone()
        finally:
            conn.close()
        return repr(row["Updated"]) if row else ""

    # Used by upload.py to copy the lists to the pit laptop
    @cherrypy.expose()
    def picklistExport(self, auth="", event=""):
        import server

        if auth != serverinfo.AUTH:
            raise cherrypy.HTTPError(401)
        conn = store.connect(server.datapath)
        try:
            return json.dumps(export(conn, event)).encode("utf-8")
        finally:
            conn.close()

    @cherrypy.expose()
    def picklistImport(self, auth="", file=None):
        import server

        if auth != serverinfo.AUTH:
            raise cherrypy.HTTPError(401)
        conn = store.connect(server.datapath)
        try:
            replace(conn, json.loads(file.file.read()))
        finally:
            conn.close()
        return "OK"
