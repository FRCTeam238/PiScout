# PiScout
2025 - This branch deviates from the original premise by utilizing the code only as a visualization tool. Data will be collected using QRScout and the parsing code will evolve from parsing images to parsing CSVs exported from a Google sheet.

Scouting system originally developed by FRC 2067 (2016) and continued by FRC 238 (2017)+.

This software implements a "Scantron" style scouting system where information is collected by bubbling in paper forms which are then scanned in and processed by the software. Data is accessible via webpages on a local server with support for an additional remote server to make data accessible over the web.

For more information about the code structure/function, installation/operation, and how to use it for your team, see the Wiki

## How it's used
PiScout runs in two places:

- **A laptop in the pit.** It works without internet. Files come from the laptop in the stands on a flash drive.
- **A cloud server**, so the team can see the data from anywhere. The pit laptop sends it everything whenever there's a connection.

Both run the same code. Install it with `pip install -r requirements.txt`.

The passwords, Blue Alliance key and cloud server address go in `private.ini`, which is never committed. The first time PiScout starts it makes that file and stops, so you can fill it in. The passwords have to be the same in both places.

If a server's `serverinfo.py` was edited for its own passwords, copy them somewhere, run `git checkout serverinfo.py`, then update and put them in `private.ini`.

### The week before an event
Do this with internet.

1. Set the event in `event.py` on both servers. Use the code from The Blue Alliance.
2. Update the cloud server first if the code changed, then the pit laptop.
3. Start `RunLocal.bat` and wait for the server window to say what it saved for use without internet. It needs the event name and the team list. The match schedule won't be published yet.

### At the event
1. Start `RunLocal.bat`.
2. Copy a CSV into the `Sheets` folder. The file name doesn't matter, and it can replace an older copy. Each file replaces that event's earlier data, so it needs to have every match so far. Edits, flags and deletions made on the website are kept.
3. Read the messages in the PiScout window. They list answers that couldn't be read, wrong team numbers, and teams that were entered twice.

If the laptop gets internet, even briefly through a phone, two things happen without any clicks:

- The match schedule is saved within five minutes, or as soon as someone opens the Matches page. It is used to check team numbers more closely and to predict matches and rankings. Records already loaded are checked against it straight away.
- Official scores are saved too, and records that don't match them go on the **Check records** page.
- Anything the cloud server doesn't have is sent within about a minute. This covers match and pit data and the edits, flags and deletions. Comments typed on the website stay on the server where they were made.

If there's never a connection, the schedule can be typed up as a CSV with the headings `Match`, `Red 1`, `Red 2`, `Red 3`, `Blue 1`, `Blue 2` and `Blue 3`, and copied into `Sheets`.

`RunUpload.bat` sends the current event again, such as after replacing the cloud server. The address is `SERVER` in `private.ini`. Leave it blank to never upload.

## Picklists
Make these on the cloud server, so everyone can see them on a phone. The team password can read them and the admin password can edit them.

- Each event can have any number of lists, such as "First pick" and "Defense". Each one has its own order, do-not-pick list, notes and weights.
- Drag teams by the handle or use the buttons. Several people can edit the same list at once. An open page picks up other people's changes within about ten seconds.
- **How teams are scored** gives each statistic a weight, and shows a score from 0 to 100 for each team. The list is never reordered by score. It's there to compare against.
- The pit laptop gets a copy of the current event's lists about once a minute while it has a connection, and keeps showing the last one without it. It can't edit them, unless `SERVER` is blank.

## Alliance selection
**Alliance selection**, in the Picking menu, takes teams off the pick lists as they're picked, so the best team left is always at the top. Everyone with the page open sees changes within a couple of seconds.

1. Before it starts, someone with the admin password opens the page, checks that the ranking matches the final one, and presses **Start**. The number of alliances and picks is filled in for the event.
2. Choose a team, or type its number and press Enter, to enter that it was picked, declined or isn't here. Teams move up to captain by themselves.
3. **Out of time** skips an alliance, which can still pick later in the round. **Undo** takes back the last thing entered, as many times as needed.

If two people enter the same pick, only the first one counts. Anyone with the team password can follow along. If a phone loses its connection, the page says so and shows when it was last up to date.

The pit laptop follows its own alliance selection, so it works without internet. Nothing is copied between it and the cloud server. The rules are in `draft.py`. Check them against the game manual each season.

## Checking records
**Check records**, in the Analysis menu, lists the records that are worth a second look. It needs official results, so the server must have had internet since the matches were played.

- **Scores that are far off:** when the three robots scouted on an alliance add up to a score more than 40% away from the official one, leaving out fouls, all three records are left out of the statistics. They count again once a correction brings the score close, or someone says they're right. If one of them can't be fixed, set it to **Left out** and the other two count.
- **Teams that weren't in the match** are also left out until the team or match number is corrected.
- **Different from the referees** lists robots whose climb doesn't match the official result. These still count.
- **Not scouted** lists the robots with no record.

If more than a quarter of alliances are far off, the form or scoring is probably wrong, so nothing is left out for its score. The limits are at the top of `review.py`.

## Analysis
- **Consistency** shows each team's typical range, best, worst and recent matches for one statistic.
- **Compare two stats** plots every team on any two statistics.
- **Scouting accuracy** compares scouted points with official scores, overall and for each scout. It needs official results too.

## Changing the form
Everything about a game is in `seasons/y<year>`.

1. Save the new QRScout config there under a new name, and point `MAIN_FORM` in `__init__.py` at it.
2. If data was already collected with the old config, keep the old one in the `FORMS` list so those files still load. The heading row decides which one is used, so this isn't needed if the headings didn't change. If only the possible answers changed, list the old ones under `values` instead. `AutoDislodge` in `seasons/y2025` is an example.
3. Restart the server. The database updates itself.

The first row of the CSV needs a heading for each question, in the order QRScout asks them. Use the question's `code`, its title ("Copy Column Names" in QRScout), or its name in PiScout. An `EventCode` column can come first.

A new question is stored and can be edited straight away. To show it elsewhere, add it to `DISPLAY`, `CHART` or `TEAM_TEXT`. Don't reuse a `code` for a different question.

## Predictions
The Rankings, Matches and Compare Alliances pages share the predictions in `predictions.py`. Each match is played 200 times. Each time, every team repeats one of its scouted matches, so the chances show how consistent teams are as well as how good they are. Teams with few matches are pulled towards the rest of the event. A team that has never been scouted counts as an average one.

## Starting a new season
1. Copy the latest folder in `seasons` to `y<year>` and replace the QRScout configs.
2. In its `__init__.py`, update `YEAR`, the names, the scoring and the display settings. Check the points needed for each ranking point, including at championships, because they can be higher there. If the official results say what each robot did, `disagreements` lists what to compare for the Check records page. It can be left out. Nothing outside the folder should need to change.
3. Set the event in `event.py` and restart.

Each season has its own database, such as `scouting2026.db`. To look at an old season, set `event.py` to one of its events and restart.

## Trying changes on your own computer
`python devserver.py` runs two copies side by side, to try picklists and other pages without touching anything real:

- **Cloud copy** at http://127.0.0.1:8100, where picklists are edited.
- **Pit copy** at http://127.0.0.1:8101, which shows the cloud copy's picklists a few seconds after they change and can't edit them.

They use copies of this season's database, kept in the `dev` folder between runs, and never upload anything.

- `--sample` makes up teams and matches instead, if you don't have a database. It needs no internet.
- `--as viewer` shows the cloud copy as someone with the team password sees it, for example on a phone. Also `--as guest` for not logged in, or `--as login` to use the login form. The default is admin.
- `--fresh` starts again from new copies, which throws away their picklists.

Pages and templates update when you reload. Restart after changing Python code.

## Tests
These check every season folder, so run them after changing one.

`python -m unittest discover tests`
