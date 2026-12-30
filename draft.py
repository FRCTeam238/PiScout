"""Follows alliance selection live, so everyone can see who is left on the pick lists.

What happened is kept as a list of steps, and everything else is worked out from them and the final
ranking. The rules are from section 10.6 of the 2026 game manual. Check them each season.
"""
import json
import time
import zlib

import cherrypy

import gamespecific as game
import picklists
import serverinfo
import store
import tba

PICK, DECLINE, ABSENT, SKIP = "pick", "decline", "absent", "skip"
MOST_ALLIANCES, MOST_ROUNDS = 8, 3
CHAMPIONSHIP_DIVISION = 3  # The Blue Alliance's event_type. Alliances have a third pick there


class DraftError(ValueError):
    """A step that isn't possible, with a message for the person who tried it"""


def alliance_count(teams):
    """Small events have as many full alliances as they can while leaving a backup team"""
    return max(1, min(MOST_ALLIANCES, (teams - 1) // 3))


# ---------------------------------------------------------------- Rules


class Draft:
    """
    Where alliance selection has got to.
    order: every team, in ranking order. steps: [[what, team, alliance number], ...]
    """

    def __init__(self, order, alliances, rounds, steps=()):
        self.order, self.rounds = list(order), rounds
        self.alliances = [{"number": n, "captain": None, "picks": []} for n in range(1, alliances + 1)]
        self.declined, self.absent = [], []
        self.round, self.waiting = 1, []  # waiting: alliances that ran out of time this round
        self._turns = self._round_order()
        self._settle()
        for step in steps:
            self.play(*step)

    def _round_order(self):
        """The first round goes up from alliance 1, and each one after that goes back the other way"""
        numbers = [a["number"] for a in self.alliances]
        return numbers if self.round % 2 else numbers[::-1]

    def _settle(self):
        """Moves on to the next round if this one is done, and brings out the captain of the alliance that's next"""
        if not self._turns and not self.waiting and self.round < self.rounds:
            self.round += 1
            self._turns = self._round_order()
        if self._turns:
            alliance = self.alliances[self._turns[0] - 1]
            left = self.left()
            if alliance["captain"] is None and left:
                alliance["captain"] = left[0]

    def left(self):
        """Teams that aren't on an alliance yet, best ranked first. Some could have declined"""
        gone = set(self.absent)
        for alliance in self.alliances:
            gone.update([alliance["captain"], *alliance["picks"]])
        return [team for team in self.order if team not in gone]

    def available(self):
        return [team for team in self.left() if team not in self.declined]

    @property
    def finished(self):
        return not self.choosing() or not self.available()

    def choosing(self):
        """The alliances that can pick now. Usually one, but any that ran out of time can come back whenever they're ready"""
        return self._turns[:1] + self.waiting

    def upcoming(self):
        """The alliance number for every pick still to come"""
        found = self._turns + self.waiting if self._turns else list(self.waiting)
        for number in range(self.round + 1, self.rounds + 1):
            numbers = [a["number"] for a in self.alliances]
            found += numbers if number % 2 else numbers[::-1]
        return found

    def next_captains(self):
        """{team: alliance number} for teams that will be captains if nobody picks them first"""
        numbers = [a["number"] for a in self.alliances if a["captain"] is None]
        return dict(zip(self.left(), numbers))

    def play(self, what, team=None, alliance=None):
        if what == SKIP:
            if not self._turns or self.finished:
                raise DraftError("There is no alliance to skip.")
            self.waiting.append(self._turns.pop(0))
        elif what == ABSENT:
            # The captain who has just been called might be the one who isn't there
            called = self.alliances[self._turns[0] - 1] if self._turns else None
            if called and called["captain"] == team and not called["picks"]:
                called["captain"] = None
            elif team not in self.left():
                raise DraftError("Team %s is already on an alliance." % team)
            self.absent.append(team)
        elif what in (PICK, DECLINE):
            if self.finished:
                raise DraftError("Alliance selection is finished.")
            if team in self.declined:
                raise DraftError("Team %s has already declined, so nobody can pick them." % team)
            if team not in self.left():
                raise DraftError("Team %s isn't available." % team)
            if what == DECLINE:
                self.declined.append(team)
            else:
                if alliance not in self.choosing():
                    raise DraftError("It isn't alliance %s's turn." % alliance)
                self.alliances[alliance - 1]["picks"].append(team)
                if alliance in self.waiting:
                    self.waiting.remove(alliance)
                else:
                    self._turns.pop(0)
        else:
            raise DraftError("Unknown step")
        self._settle()

    def about(self, team):
        """One sentence on where a team stands"""
        if team not in self.order:
            return ""
        coming = self.upcoming()

        def turn(number):
            if self.finished or number not in coming:
                return "with no picks left to make"
            if number in self.choosing():
                return "and it's our pick now"
            before = coming.index(number)
            return "picking after %d more" % before

        for alliance in self.alliances:
            if team == alliance["captain"] or team in alliance["picks"]:
                return "We're on alliance %d, %s." % (alliance["number"], turn(alliance["number"]))
        if team in self.absent:
            return "We're marked as not here."
        captains = self.next_captains()
        if team in captains:
            return "We'll be captain of alliance %d unless someone picks us first, %s." % (captains[team], turn(captains[team]))
        if self.finished:
            return "We weren't picked."
        needed = self.left().index(team) - len(captains) + 1
        if self.round == 1 and needed <= len(self._turns) + len(self.waiting):
            return "We'll move up to captain if %d more team%s ranked above us %s picked." % (needed, "" if needed == 1 else "s", "is" if needed == 1 else "are")
        return "We're waiting to be picked."


# ---------------------------------------------------------------- Storage


def load(conn, event):
    """The saved draft as a dictionary, or None if it hasn't been started"""
    row = conn.execute("SELECT * FROM Drafts WHERE EventCode=?", (event,)).fetchone()
    return row and {**dict(row), "Teams": json.loads(row["Teams"]), "Steps": json.loads(row["Steps"])}


def replay(saved, steps=None):
    return Draft(saved["Teams"], saved["Alliances"], saved["Rounds"], saved["Steps"] if steps is None else steps)


def start(conn, event, teams, alliances, rounds, keep=False):
    """Starts a draft again from nothing, or keeps what has happened and only corrects the setup"""
    if len(set(teams)) != len(teams):
        twice = next(t for t in teams if teams.count(t) > 1)
        raise DraftError("Team %d is in the ranking twice." % twice)
    if not (1 <= alliances <= MOST_ALLIANCES and 1 <= rounds <= MOST_ROUNDS):
        raise DraftError("That many alliances or picks isn't possible.")
    if len(teams) <= alliances:
        raise DraftError("There need to be more teams than alliances.")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        saved = load(conn, event)
        steps = saved["Steps"] if keep and saved else []
        try:
            Draft(teams, alliances, rounds, steps)
        except DraftError as e:
            raise DraftError("That doesn't fit with what has already been entered: %s" % e)
        conn.execute("INSERT OR REPLACE INTO Drafts VALUES (?,?,?,?,?,?)", (event, json.dumps(teams), alliances, rounds, json.dumps(steps), time.time()))


def change(conn, event, seen, action):
    """
    Saves action(steps), which returns the new steps. seen is how many steps the person's page was showing. If someone
    else got there first nothing is saved, because the same pick entered twice would go to the next alliance.
    """
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        saved = load(conn, event)
        if saved is None:
            raise DraftError("Alliance selection hasn't been started.")
        if len(saved["Steps"]) != seen:
            raise DraftError("Someone else just entered something. Check the page and try again.")
        steps = action(saved["Steps"])
        replay(saved, steps)
        conn.execute("UPDATE Drafts SET Steps=?, Updated=? WHERE EventCode=?", (json.dumps(steps), time.time(), event))


def version(conn, event):
    """Changes whenever the draft or any of the event's pick lists do"""
    draft = conn.execute("SELECT Updated FROM Drafts WHERE EventCode=?", (event,)).fetchone()
    lists = conn.execute("SELECT MAX(Updated), COUNT(*) FROM Picklists WHERE EventCode=? AND Deleted=0", (event,)).fetchone()
    return repr(draft["Updated"]) if draft else "", "%r %d" % tuple(lists)


def describe(saved, home):
    """What the page needs to show a draft"""
    draft = replay(saved)
    available = draft.available()
    return {
        "count": len(saved["Steps"]),
        "round": draft.round,
        "rounds": draft.rounds,
        "finished": draft.finished,
        "choosing": [] if draft.finished else draft.choosing(),
        "canSkip": bool(draft._turns) and not draft.finished,
        "alliances": draft.alliances,
        "captains": draft.next_captains(),
        "available": available,
        "declined": draft.declined,
        "absent": draft.absent,
        "us": draft.about(home),
        "ourTurn": not draft.finished and any(home in [a["captain"], *a["picks"]] for a in draft.alliances if a["number"] in draft.choosing()),
        "setup": zlib.crc32(repr([saved["Teams"], saved["Alliances"], saved["Rounds"]]).encode()),  # the tables are out of date when this changes
        "last": saved["Steps"][-1] if saved["Steps"] else None,
    }


def ranking(event, attending):
    """(teams in ranking order, how many qualification matches haven't been played). Teams with no ranking go at the end"""
    ranked = [int(r["team_key"][3:]) for r in sorted(tba.rankings(event), key=lambda r: r["rank"]) if r["team_key"][3:].isdigit()]
    unplayed = sum(m["comp_level"] == "qm" and m["alliances"]["red"]["score"] < 0 for m in tba.matches(event))
    return ranked + sorted(set(attending) - set(ranked)), (unplayed if ranked else None)


# ---------------------------------------------------------------- Pages


class DraftPages:
    @cherrypy.expose()
    def draft(self):
        import server

        server.sessionCheck()
        if not server.checkAuth(False):
            raise cherrypy.HTTPError(401, "Please log in to follow alliance selection")
        self.database_exists()
        event = server.getEvent()
        conn = store.connect(server.datapath)
        try:
            saved = load(conn, event)
            now = version(conn, event)
            lists = []
            rows = {}
            for one in picklists.lists(conn, event):
                weights = json.loads(one["Weights"])
                parts = self._parts(conn, one["Id"], event, weights)
                lists.append({"id": one["Id"], "name": one["Name"], "rows": parts[picklists.PICK], "scored": bool(weights)})
                for status, found in parts.items():
                    for row in found:
                        team = rows.setdefault(row["team"], {"team": row["team"], "stats": row["stats"], "notes": [], "dnp": []})
                        if row["note"] and row["note"] not in team["notes"]:
                            team["notes"].append(row["note"])
                        if status == picklists.DNP:
                            team["dnp"].append(one["Name"])
            if not lists:
                rows = {r["Team"]: {"team": r["Team"], "stats": r, "notes": [], "dnp": []} for r in server.getAggregateData(Event=event, Mode=server.getMode())}
        finally:
            conn.close()
        attending = set(rows) | tba.teams(event)
        suggested, unplayed = ranking(event, attending)
        order = saved["Teams"] if saved else suggested
        nothing = {"stats": {}, "notes": [], "dnp": []}
        details = tba.details(event) or {}
        return server.render(
            "draft.xhtml", "Alliance selection",
            eventCode=event,
            started=saved is not None,
            state=describe(saved, server.HOME_TEAM) if saved else {},
            version=now,
            lists=lists,
            everyone=[{**nothing, "team": team, **rows.get(team, {}), "rank": rank} for rank, team in enumerate(order, 1)],
            columns=[c for c in game.DISPLAY_FIELDS if c != "Team"],
            editable=server.checkAuth(True),
            order=order,
            unplayed=unplayed,
            alliances=saved["Alliances"] if saved else alliance_count(len(order)),
            rounds=saved["Rounds"] if saved else 3 if details.get("event_type") == CHAMPIONSHIP_DIVISION else 2,
            remote=serverinfo.SERVER if server.localInstance else "",
        )

    @cherrypy.expose()
    def draftState(self, event="", draft="", lists=""):
        """What open pages ask for every couple of seconds. Nearly always the answer is that nothing changed"""
        import server

        server.sessionCheck()
        if not server.checkAuth(False):
            raise cherrypy.HTTPError(401)
        conn = store.connect(server.datapath)
        try:
            now = version(conn, event)
            reply = {"draft": now[0], "lists": now[1]}
            if now[0] and now[0] != draft:
                reply["state"] = describe(load(conn, event), server.HOME_TEAM)
        finally:
            conn.close()
        cherrypy.response.headers["Content-Type"] = "application/json"
        cherrypy.response.headers["Cache-Control"] = "no-store"
        return json.dumps(reply).encode()

    def _change_draft(self, event, action):
        """Runs action(conn) if this person can edit, then answers with where the draft is now"""
        import server

        server.sessionCheck()
        if cherrypy.request.method != "POST":
            raise cherrypy.HTTPError(405)
        if not server.checkAuth(True):
            raise cherrypy.HTTPError(401, "Please log in as an admin to enter picks.")
        problem = ""
        conn = store.connect(server.datapath)
        try:
            action(conn)
        except DraftError as e:
            problem = str(e)
        finally:
            conn.close()
        return json.dumps({**json.loads(self.draftState(event)), "problem": problem}).encode()

    @cherrypy.expose()
    def draftStart(self, event="", teams="", alliances="", rounds="", keep=""):
        words = teams.replace(",", " ").split()
        if not (all(w.isdigit() for w in words) and alliances.isdigit() and rounds.isdigit()):
            raise cherrypy.HTTPError(400, "The ranking can only have team numbers in it")
        return self._change_draft(event, lambda conn: start(conn, event, [int(w) for w in words], int(alliances), int(rounds), bool(keep)))

    @cherrypy.expose()
    def draftStep(self, event="", seen="", what="", team="", alliance=""):
        if not seen.isdigit() or what not in (PICK, DECLINE, ABSENT, SKIP) or not (what == SKIP or team.isdigit()) or not (what != PICK or alliance.isdigit()):
            raise cherrypy.HTTPError(400)
        step = [what, int(team) if team.isdigit() else None, int(alliance) if what == PICK else None]
        return self._change_draft(event, lambda conn: change(conn, event, int(seen), lambda steps: steps + [step]))

    @cherrypy.expose()
    def draftUndo(self, event="", seen=""):
        if not seen.isdigit():
            raise cherrypy.HTTPError(400)
        return self._change_draft(event, lambda conn: change(conn, event, int(seen), lambda steps: steps[:-1]))
