"""Everything PiScout gets from The Blue Alliance.

The server in the pit often has no internet, so nothing here is required for it to work. Each
answer is saved in the cache folder, and the saved copy is used when there is no connection.
Lookups run in the background because Wi-Fi without internet can take 20 seconds to fail.
"""
import json
import os
import re
import threading
import time

import requests

import serverinfo

URL = "https://www.thebluealliance.com/api/v3/"
FOLDER = "cache"
WAIT = 4  # the most seconds a page waits for an answer. It doesn't wait at all while offline
FRESH = 60  # seconds before the same thing is looked up again

online = None  # None until the first lookup finishes or takes too long

_refused = False  # whether the message about the key has been shown

_lock = threading.Lock()
_running = {}
_tried = {}


def _file(path):
    return os.path.join(FOLDER, re.sub(r"\W", "_", path) + ".json")


def _read(path):
    try:
        with open(_file(path), encoding="utf-8") as file:
            return json.load(file)
    except (OSError, ValueError):
        return None


def _save(path, data):
    os.makedirs(FOLDER, exist_ok=True)
    temporary = "%s.%d" % (_file(path), threading.get_ident())
    with open(temporary, "w", encoding="utf-8") as file:
        json.dump(data, file)
    os.replace(temporary, _file(path))


def _fetch(path):
    global online, _refused
    try:
        reply = requests.get(URL + path, headers={"X-TBA-Auth-Key": serverinfo.TBA_KEY}, timeout=(5, 15))
        data = reply.json()  # a Wi-Fi login page isn't JSON
        online = True
        if reply.status_code == 401 and not _refused:
            _refused = True
            print("The Blue Alliance didn't accept the TBA_KEY in private.ini, so nothing new can come from it.")
        if reply.status_code == 200 and data:  # keep what we have if there's nothing published
            _save(path, data)
    except (requests.RequestException, ValueError):
        online = False
    except OSError as e:
        print("Couldn't save %s: %s" % (path, e))
    finally:
        with _lock:
            _tried[path] = time.monotonic()
            _running.pop(path, None)


def get(path):
    """Returns the newest answer available, or None if there has never been one"""
    global online
    with _lock:
        lookup = _running.get(path)
        if lookup is None and time.monotonic() - _tried.get(path, -FRESH) >= FRESH:
            lookup = _running[path] = threading.Thread(target=_fetch, args=(path,), daemon=True)
            lookup.start()
    if lookup is not None and online is not False:
        lookup.join(WAIT)
        if lookup.is_alive():
            online = False  # if it does finish, this is set back to True
    return _read(path)


def details(event):
    return get("event/%s/simple" % event)


def matches(event):
    return get("event/%s/matches" % event) or []


def saved_matches(event):
    """The last copy, without looking for a newer one"""
    return _read("event/%s/matches" % event) or []


def rankings(event):
    return (get("event/%s/rankings" % event) or {}).get("rankings") or []


def teams(event):
    """The team numbers at an event. This is usually known weeks ahead"""
    return {team["team_number"] for team in get("event/%s/teams/simple" % event) or []}


def schedule(event):
    """The teams and robot positions in each qualification match: {match: {team: "R1"}}"""
    return robots(matches(event))


def robots(matches):
    found = {}
    for match in matches:
        if match["comp_level"] == "qm":
            found[match["match_number"]] = {
                int(key[3:]): color[0].upper() + str(i + 1)
                for color in ("red", "blue")
                for i, key in enumerate(match["alliances"][color]["team_keys"])
                if key[3:].isdigit()
            }
    return found


def save_schedule(event, schedule):
    """Saves a schedule that was typed in. The Blue Alliance's replaces it once there's a connection"""
    data = []
    for number, robots in schedule.items():
        teams = {position: "frc%d" % team for team, position in robots.items()}
        alliances = {
            color: {"score": -1, "team_keys": [teams[color[0].upper() + n] for n in "123"]} for color in ("red", "blue")
        }
        data.append({"key": "%s_qm%d" % (event, number), "comp_level": "qm", "set_number": 1, "match_number": number, "alliances": alliances})
    _save("event/%s/matches" % event, data)


def photo(team, year):
    """The address of a picture of the robot. Pictures aren't saved, so there are none while offline"""
    media = get("team/frc%s/media/%d" % (team, year)) or []
    if online:
        for item in media:
            if item["type"] == "imgur":
                return "https://i.imgur.com/" + item["foreign_key"] + "m.jpg"
            if item["type"] == "cdphotothread" and item.get("direct_url"):
                return item["direct_url"]
    return ""


def keep_updated(event, changed):
    """
    Keeps an event's information saved for when there's no connection. Runs in its own thread for as
    long as the server does, and calls changed() when there is something new.
    """
    last = results = None
    while True:
        for path in ("event/%s/simple", "event/%s/teams/simple", "event/%s/matches", "event/%s/rankings"):
            _fetch(path % event)  # nobody is waiting for this, so it can take its time
        found = (_read("event/%s/simple" % event) or {}, teams(event), len(schedule(event)))
        newest = saved_matches(event)
        if found != last or newest != results:
            results = newest
            changed()
        if found != last:
            last = found
            print("\n%s, saved for use without internet:" % event)
            print("  Event name and dates: %s" % (found[0].get("name") or "MISSING"))
            print("  Team list: %s" % ("%d teams" % len(found[1]) if found[1] else "MISSING"))
            print("  Match schedule: %s\n" % ("%d matches" % found[2] if found[2] else "not published yet, or no internet since it was"))
        time.sleep(300 if found[0] and found[1] and online else 30)
