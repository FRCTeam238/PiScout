"""Predicts matches from what has been scouted. What counts for points comes from predict() in the season files.

A chance is worked out by playing the match many times. Each time, every team repeats one of its scouted
matches, picked at random. An alliance that reaches a bonus in 70 of 100 tries has a 70% chance of earning it.
"""
import math
import random

import metrics

TRIES = 200
# Every team also gets this many matches that could be anyone's at the event, so one or two
# good matches don't make a sure thing. They matter less as a team plays more.
BORROWED = 1
LEAST_SPREAD = 0.1  # of the two scores added together, for when little has been scouted
BONUSES = ("RP1", "RP2", "RP3")


def _number(team):
    return int(team) if str(team).isdigit() else 0


class Predictor:
    def __init__(self, conn, season, event, fields):
        """fields: the names of everything that can be averaged"""
        self.season, self.event, self.fields = season, event, list(fields)
        self.here = metrics.records(conn, event)
        self.everywhere = metrics.records(conn)
        # Any match at this event. Before the first one, any match at all
        everyone = self.here or self.everywhere
        self.anyone = [row for team in sorted(everyone) for row in everyone[team]]
        self.ready = bool(self.anyone)
        self._average = metrics.averages(self.anyone, self.fields) if self.ready else {f: 0 for f in self.fields}
        self._alliances = {}

    def matches(self, team):
        """A team's matches at this event, or its latest ones at other events if it has none here"""
        team = _number(team)
        return self.here.get(team) or self.everywhere.get(team, [])[-metrics.SEASON:]

    def alliance(self, teams):
        """{score, spread, RP1, RP2, RP3}. The bonus ranking points are chances from 0 to 1"""
        key = tuple(sorted(_number(t) for t in teams))
        if key not in self._alliances:
            self._alliances[key] = self._play(key)
        return self._alliances[key]

    def _play(self, teams):
        found = [self.matches(t) for t in teams]
        # A team nobody has scouted counts as an average one
        averages = [metrics.averages(rows, self.fields) if rows else self._average for rows in found]
        result = {"score": self.season.predict(self.event, averages)["score"], "spread": 0, **{b: 0 for b in BONUSES}}
        if not self.ready:
            return result
        pick = random.Random(repr(teams))  # the same teams always get the same answer
        tries = []
        for _ in range(TRIES):
            rows = [pick.choice(rows if pick.random() * (len(rows) + BORROWED) < len(rows) else self.anyone) for rows in found]
            tries.append(self.season.predict(self.event, rows))
        scores = [t["score"] for t in tries]
        middle = metrics.mean(scores)
        result["spread"] = math.sqrt(metrics.mean([(s - middle) ** 2 for s in scores]))
        for bonus in BONUSES:
            result[bonus] = metrics.mean([t[bonus] for t in tries])
        return result

    def match(self, blue, red):
        """
        {"blue": {...}, "red": {...}} with everything from alliance(), and
        win: the chance of winning, from 0 to 1
        points: the ranking points to expect. A 60% chance of 3 points counts as 1.8
        """
        sides = {"blue": dict(self.alliance(blue)), "red": dict(self.alliance(red))}
        ahead = sides["blue"]["score"] - sides["red"]["score"]
        spread = max(
            math.hypot(sides["blue"]["spread"], sides["red"]["spread"]),
            LEAST_SPREAD * (sides["blue"]["score"] + sides["red"]["score"]),
        )
        chance = 0.5 * (1 + math.erf(ahead / spread / math.sqrt(2))) if spread > 0 else 0.5
        chance = min(max(chance, 0.01), 0.99)  # nothing is certain
        sides["blue"]["win"], sides["red"]["win"] = chance, 1 - chance
        for side in sides.values():
            side["points"] = self.season.WIN_RP * side["win"] + sum(side[b] for b in BONUSES)
        return sides
