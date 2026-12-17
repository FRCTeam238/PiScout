"""The names the server uses for game data. All of it comes from the season package."""
import seasons
import store
from event import CURRENT_EVENT

season = seasons.load(CURRENT_EVENT)

_kinds = {"Match": "number", "Team": "number", **store.columns(season.MAIN_FORM), "Flag": "number"}
_blank = {name: "" if kind in ("text", "choice") else 0 for name, kind in _kinds.items()}

# Fields that can be changed on the edit page
SCOUT_FIELDS = dict(_blank)
SCOUT_CHOICES = {q.name: q.choices for q in season.MAIN_FORM.questions if q.kind == "choice"}

# Fields that can be averaged, including the calculated ones
NUMERIC_FIELDS = {name: 0 for name, value in _blank.items() if value == 0}
NUMERIC_FIELDS.update({name: 0 for name in season.metrics(_blank)})

DISPLAY_FIELDS = {name: 0 for name in season.DISPLAY}

# Display fields only shown when logged in or on local
HIDDEN_DISPLAY_FIELDS = {}

CHART_FIELDS = {"match": 0, **{name: 0 for name in season.CHART}}

_pit_kinds = store.columns(season.PIT_FORM)
PIT_SCOUT_FIELDS = {"TeamNumber": 0, **{name: 0 for name in _pit_kinds}}
_pit_multi = {q.name: [n for n in _pit_kinds if n[len(q.name):] in q.choices and n.startswith(q.name)] for q in season.PIT_FORM.questions if q.kind == "multi"}
PIT_DISPLAY_FIELDS = {column: 0 for name in season.PIT_DISPLAY for column in _pit_multi.get(name, [name])}


def pitValue(name, value):
    """A pit answer as shown on the website"""
    if _pit_kinds.get(name) == "bool":
        return "TRUE" if value else "FALSE"
    return value


def generateTeamText(e):
    """The text for one match in the table on the team page"""
    return {column: store.describe(season.MAIN_FORM, e, fields) for column, fields in season.TEAM_TEXT.items()}


def generateChartData(e):
    return {key: e[key] for key in CHART_FIELDS}


def predictor(event):
    """
    Returns a function that predicts an alliance's score and ranking points from its team numbers.
    It uses this event's data where a team has any, then the team's latest matches at other events.
    """
    import server

    here = {row["Team"]: row for row in server.getAggregateData(Event=event, Mode="Averages")}
    season_averages = {row["Team"]: row for row in server.getAggregateData(Mode="Averages")}

    def predict(teams):
        numbers = [int(n) if str(n).isdigit() else 0 for n in teams]
        return season.predict(event, [here.get(n) or season_averages.get(n) or NUMERIC_FIELDS for n in numbers])

    return predict
