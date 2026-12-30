"""
Runs PiScout for development, with a cloud copy and a pit laptop copy side by side.

    python devserver.py             copies of this season's database
    python devserver.py --sample    made-up teams and matches, if you don't have a database
    python devserver.py --as viewer what someone logged in with the team password sees on the cloud

Cloud copy: http://127.0.0.1:8100  Edit picklists here.
Pit copy:   http://127.0.0.1:8101  Read-only, and gets the cloud's picklists every few seconds.

Nothing is ever uploaded to the real server, and the real database isn't changed: both copies
are in the dev folder and are kept between runs. --fresh starts again from new copies.
Templates and pages update when reloaded. Restart after changing Python code.
"""
import argparse
import os
import random
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.join(HERE, "dev")
CLOUD, PIT = 8100, 8101


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--sample", action="store_true", help="use made-up data instead of a copy of the database")
    parser.add_argument("--fresh", action="store_true", help="throw away the dev copies, including their picklists")
    parser.add_argument("--as", dest="who", default="admin", choices=["admin", "viewer", "guest", "login"],
                        help="who you are on the cloud copy: admin (default), viewer (team password), guest (not logged in), or login to use the login form")
    parser.add_argument("--role", choices=["cloud", "pit"], help=argparse.SUPPRESS)  # set when this script starts itself
    options = parser.parse_args()
    if options.role:
        serve(options)
        return

    os.makedirs(FOLDER, exist_ok=True)
    if options.fresh:
        for name in os.listdir(FOLDER):
            if name.endswith(".db"):
                os.remove(os.path.join(FOLDER, name))
    arguments = [a for a in sys.argv[1:] if a != "--fresh"]
    # The pit copy is started second so it can copy from the cloud copy straight away
    children = [subprocess.Popen([sys.executable, __file__, "--role", role] + arguments, cwd=HERE) for role in ("cloud", "pit")]
    try:
        while all(child.poll() is None for child in children):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    for child in children:
        if child.poll() is None:
            child.terminate()


def serve(options):
    os.chdir(HERE)
    sys.path.insert(0, HERE)
    import event

    if options.sample:
        event.CURRENT_EVENT = event.CURRENT_EVENT[:4] + "dev"  # a made-up event in the same season

    # Settings that have to be in place before the server is imported
    import serverinfo

    # Made-up passwords, so this works without private.ini and never uses the real ones
    serverinfo.AUTH, serverinfo.ADMIN = "team", "admin"
    serverinfo.SERVER = "http://127.0.0.1:%d" % CLOUD if options.role == "pit" else ""
    import tba

    if options.sample:
        tba.online = False  # The Blue Alliance has nothing for a made-up event, so pages don't wait for it
        tba.FOLDER = os.path.join(FOLDER, "cache")  # where its made-up schedule is kept

    import cherrypy
    import gamespecific as game
    import server
    import store
    import upload

    sys.stdout.reconfigure(line_buffering=True)  # messages show straight away even when the output goes to a file
    path = os.path.join(FOLDER, "%s%d.db" % (options.role, game.season.YEAR))
    if options.sample:
        path = path.replace(".db", "sample.db")
    if not os.path.exists(path):
        if options.sample:
            make_sample(path, game.season, event.CURRENT_EVENT)
        elif os.path.exists(server.datapath):
            shutil.copyfile(server.datapath, path)
        else:
            sys.exit("There's no %s to copy. Use --sample for made-up data." % server.datapath)
    if options.sample:
        make_results(path, game.season, event.CURRENT_EVENT)
    server.datapath = path

    port = PIT if options.role == "pit" else CLOUD
    server.localInstance = options.role == "pit"
    config = server.localConf if options.role == "pit" else server.remoteConf
    config["global"].update({"server.socket_host": "127.0.0.1", "server.socket_port": port, "engine.autoreload.on": False})
    # Browsers share cookies between ports, so each copy needs its own or they log each other out
    config["/"]["tools.sessions.name"] = "piscout_dev_" + options.role

    if options.role == "cloud" and options.who != "login":
        cherrypy.tools.dev_user = cherrypy.Tool("before_handler", _act_as)
        config["/"].update({"tools.dev_user.on": True, "tools.dev_user.who": options.who})

    if options.role == "pit":
        upload.LOCAL = "http://127.0.0.1:%d" % PIT
        threading.Thread(target=_copy_picklists, args=(upload,), daemon=True).start()
        print("Pit copy:   http://127.0.0.1:%d  (read-only picklists, copied from the cloud copy)" % PIT)
    else:
        print("Cloud copy: http://127.0.0.1:%d  (you are %s)" % (CLOUD, options.who))
        if options.who == "login":
            print("  the passwords here are %s, or %s for an admin" % (serverinfo.AUTH, serverinfo.ADMIN))
    print("  database: %s, event %s" % (os.path.relpath(path), event.CURRENT_EVENT))

    cherrypy.config.update({"log.screen": False})
    cherrypy.quickstart(server.ScoutServer(), "/", config)


def _act_as(who):
    import cherrypy
    import serverinfo

    cherrypy.session["auth"] = serverinfo.AUTH if who in ("admin", "viewer") else ""
    cherrypy.session["admin"] = serverinfo.ADMIN if who == "admin" else ""


def _copy_picklists(upload):
    time.sleep(3)  # wait for both servers to start
    while True:
        try:
            for message in upload.copyPicklists():
                print("Pit copy: " + message)
        except Exception as e:
            print("Pit copy: picklists not copied: %s" % e)
        time.sleep(5)


# ---------------------------------------------------------------- Made-up data

TEAMS = 36
MATCHES = 60
PLAYED = 40  # the rest are still to play, so they are predicted
WRONG = (7, 29, 54, 71)  # alliances with a score that doesn't match what was scouted


def make_sample(path, season, event):
    """Made-up match records for the season's current form. Better teams get bigger numbers."""
    import scoutforms
    import store
    import tba

    rng = random.Random(238)
    teams = rng.sample(range(1000, 10000), TEAMS)
    teams[0] = 238
    skill = {team: rng.uniform(0.2, 1) for team in teams}
    form = season.MAIN_FORM
    positions = ["R1", "R2", "R3", "B1", "B2", "B3"]
    rows, order = [], []
    for match in range(1, MATCHES + 1):
        if len(order) < 6:
            order += rng.sample(teams, len(teams))
        playing, order = order[:6], order[6:]
        for robot, team in zip(positions, playing):
            known = {"Match": match, "Team": team, "Robot": robot, "Scouter": "DEV", "Comments": ""}
            rows.append([known[c.name] if c.name in known else _answer(c, skill[team], rng) for c in form.columns])

    import csv
    import io

    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow([c.name for c in form.columns])
    writer.writerows(rows)
    imported = scoutforms.read(text.getvalue().encode("utf-8"), [form], event, season.YEAR)
    schedule = {}
    for record in imported.records:
        schedule.setdefault(record["match"], {})[record["team"]] = record["robot"]

    tba.save_schedule(event, schedule)
    conn = store.connect(path)
    try:
        store.setup(conn, season)
        store.save_import(conn, season, imported, {event: schedule})
        with conn:
            conn.execute("UPDATE Events SET Name='Made-up event' WHERE EventCode=?", (event,))
    finally:
        conn.close()


def make_results(path, season, event):
    """Made-up official results that are close to what was scouted, except for a few to find on the Check records page"""
    import review
    import store
    import tba

    matches = tba.saved_matches(event)
    conn = store.connect(path)
    try:
        if not any(m.get("score_breakdown") for m in matches) or not all("rank" in r for r in tba.rankings(event)):
            _play(conn, season, event, matches)
        with conn:
            review.refresh(conn, event)
    finally:
        conn.close()


def _play(conn, season, event, matches):
    import tba

    rng = random.Random(238)
    records = {(r["Match"], r["Team"]): dict(r) for r in conn.execute("SELECT * FROM ScoutRecords WHERE EventCode=?", (event,))}
    earned, alliance = {}, 0
    for match in matches:
        if match["match_number"] > PLAYED:
            continue
        match["score_breakdown"], bonuses = {}, {}
        for color in ("red", "blue"):
            playing = [records.get((match["match_number"], int(key[3:]))) for key in match["alliances"][color]["team_keys"]]
            playing = [r for r in playing if r]
            score = round(sum(r["Points"] for r in playing) * (0.45 if alliance in WRONG else rng.uniform(0.92, 1.08)))
            match["alliances"][color]["score"] = score
            match["score_breakdown"][color] = {"totalPoints": score, "foulPoints": 0}
            bonuses[color] = sum(season.predict(event, playing)[name] for name in ("RP1", "RP2", "RP3")) if playing else 0
            alliance += 1
        for color, other in (("red", "blue"), ("blue", "red")):
            ours, theirs = match["alliances"][color]["score"], match["alliances"][other]["score"]
            points = bonuses[color] + (season.WIN_RP if ours > theirs else season.TIE_RP if ours == theirs else 0)
            for key in match["alliances"][color]["team_keys"]:
                earned.setdefault(key, []).append((points, ours))
    tba._save("event/%s/matches" % event, matches)
    averages = {key: [sum(p for p, _ in got) / len(got), sum(s for _, s in got) / len(got)] for key, got in earned.items()}
    tba._save("event/%s/rankings" % event, {"rankings": [
        {"rank": rank, "team_key": key, "matches_played": len(earned[key]), "sort_orders": averages[key]}
        for rank, key in enumerate(sorted(averages, key=averages.get, reverse=True), 1)
    ]})


def _answer(column, skill, rng):
    if column.kind == "bool":
        return "TRUE" if rng.random() < 0.15 else "FALSE"
    if column.kind == "text":
        return ""
    if column.choices and column.kind == "number":  # a rating
        return column.choices[min(len(column.choices) - 1, int(skill * len(column.choices) + rng.uniform(-1, 1)))]
    if column.kind == "number":
        return max(0, round(rng.gauss(skill, 0.15) * (5 if column.name.endswith("_count") else 60)))
    if column.kind == "choice":
        return rng.choice(column.choices)
    return ",".join(rng.sample(column.choices, rng.randint(1, min(2, len(column.choices)))))


if __name__ == "__main__":
    main()
