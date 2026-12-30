"""Reads scouting CSVs using the QRScout config files that produced them.

A Form is one QRScout config. It knows the columns that config produces, so nothing
about an individual question needs to be written in code. Adding a question to the
config JSON is enough for it to be imported, stored and shown on the edit page.
"""
import csv
import io
import json
import re

# Columns that identify a record instead of describing what the robot did
KEY_FIELDS = ("EventCode", "Scouter", "Match", "Robot", "Team", "Comments")

_KINDS = {
    "text": "text",
    "image": "text",
    "number": "number",
    "range": "number",
    "counter": "number",
    "multi-counter": "number",
    "timer": "number",
    "TBA-match-number": "number",
    "TBA-team-and-robot": "number",
    "boolean": "bool",
    "select": "choice",
    "multi-select": "multi",
    "checkbox-select": "multi",
}

# Answers that mean "nothing selected" in a multi-select
_NOTHING = ("no", "none", "noaction")


class FormError(Exception):
    """The file can't be imported at all. Nothing stored should change."""


def normalize(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


class Column:
    def __init__(self, name, kind, headers, choices=None, values=None):
        self.name = name
        self.kind = kind
        self.headers = {normalize(h) for h in headers}
        self.choices = list(choices or {})
        self._lookup = {}
        for value, label in (choices or {}).items():
            self._lookup[normalize(label)] = value
        for value in self.choices:
            self._lookup[normalize(value)] = value
        for value, meaning in (values or {}).items():
            self._lookup[normalize(value)] = meaning
        if values:
            # Keep the meanings, in order, without repeats
            self.choices = list(dict.fromkeys(values.get(c, c) for c in self.choices))
        # A select whose options are all numbers (a 0-5 rating) is a number
        if kind == "choice" and self.choices and all(c.isdigit() for c in self.choices):
            self.kind = "number"

    def parse(self, text):
        """Returns (value, problem). A blank is None: not answered, which isn't the same as 0."""
        text = text.strip()
        if text == "":
            return None, None
        if self.kind == "text":
            return text, None
        if self.kind == "number":
            for candidate in (text, self._lookup.get(normalize(text))):
                try:
                    number = float(candidate)
                    return (int(number) if number == int(number) else number), None
                except (TypeError, ValueError, OverflowError):
                    pass
            return None, "'%s' is not a number" % text
        if self.kind == "bool":
            if text.lower() in ("true", "false"):
                return text.lower() == "true", None
            return None, "'%s' is not TRUE or FALSE" % text
        if self.kind == "choice":
            if normalize(text) in self._lookup:
                return self._lookup[normalize(text)], None
            return None, "'%s' is not one of %s" % (text, ", ".join(self.choices))
        picked, unknown = [], []
        for part in text.split(","):
            key = normalize(part)
            if key in _NOTHING or not key:
                continue
            (picked if key in self._lookup else unknown).append(self._lookup.get(key, part.strip()))
        problem = "'%s' is not one of %s" % (", ".join(unknown), ", ".join(self.choices)) if unknown else None
        return picked, problem


class Form:
    """
    names:   QRScout code -> the name PiScout uses. Codes not listed keep their own name.
    headers: PiScout name -> other column headings that mean the same thing
    values:  PiScout name -> {recorded answer: what it means}, for answers that were renamed or
             recorded differently under the same heading
    convert: function(answers) that fills in PiScout fields this form asks differently
    """

    def __init__(self, name, kind, path, names=None, headers=None, values=None, convert=None):
        self.name = name
        self.kind = kind
        self.convert = convert
        names, headers, values = names or {}, headers or {}, values or {}
        with open(path, encoding="utf-8-sig") as file:
            config = json.load(file)

        self.columns = []
        for section in config["sections"]:
            for field in section["fields"]:
                if field["type"] == "action-tracker":
                    self.columns += self._actions(field)
                    continue
                column = names.get(field["code"], field["code"])
                self.columns.append(
                    Column(
                        column,
                        _KINDS[field["type"]],
                        [column, field["code"], field["title"], *headers.get(column, [])],
                        field.get("choices"),
                        values.get(column),
                    )
                )

        repeated = {c.name for c in self.columns if [o.name for o in self.columns].count(c.name) > 1}
        if repeated:
            raise FormError("%s uses the same code for more than one question: %s" % (path, ", ".join(sorted(repeated))))
        missing = {"Match", "Team"} if kind == "match" else {"Team"}
        missing -= {c.name for c in self.columns}
        if missing:
            raise FormError("%s has no question for %s" % (path, ", ".join(sorted(missing))))

    # QRScout writes two columns for each action: how many times, and when
    @staticmethod
    def _actions(field):
        title = field["title"].lower()
        phase = next((p for p in ("Auto", "Teleop", "Endgame") if p.lower() in title), field["title"].split(" ")[0])
        columns = []
        for action in field["actions"]:
            code = field["code"] + "_" + action["code"]
            label = "%s in %s" % (action["label"], phase)
            columns.append(Column(code + "_count", "number", [code + "_count", label + " (count)"]))
            columns.append(Column(code + "_times", "text", [code + "_times", label + " (timestamps)"]))
        return columns

    @property
    def questions(self):
        return [c for c in self.columns if c.name not in KEY_FIELDS]

    def match_header(self, header):
        """Returns (has an EventCode column, number of leading columns that match, whether all of them do)"""
        header = [normalize(h) for h in header]
        while header and not header[-1]:
            header.pop()
        has_event = bool(header) and header[0] == "eventcode"
        header = header[1:] if has_event else header
        good = 0
        for column, heading in zip(self.columns, header):
            if heading not in column.headers:
                break
            good += 1
        return has_event, good, good == len(self.columns) == len(header)


class Import:
    def __init__(self):
        self.records = []
        self.problems = []  # (line number, message)
        self.skipped = 0


def decode(data):
    """Google Sheets writes UTF-8, OpenOffice and Excel often write Windows-1252"""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _identify(header, forms):
    for form in forms:
        has_event, _, complete = form.match_header(header)
        if complete:
            return form, has_event
    return None, False


class _EventCodes:
    """Works out which event a row belongs to. The column is usually filled in by hand or dragged down the sheet."""

    def __init__(self, rows, default, year):
        self.default = default
        self.year = str(year)
        self.notes = {}  # (code it was read as, why) -> [first line, number of rows, first code, last code]
        codes = {row[0].strip().lower() for _, row in rows}
        self.known = {code for code in codes | {default} if code.startswith(self.year)}

    def read(self, text, line):
        """Returns the event code, or None if it's for another year"""
        code = text.strip().lower()
        if not code:
            return self.default
        event, why = code, None
        if not code[:4].isdigit():
            event, why = self.year + code, "has no year"
        elif not code.startswith(self.year):
            event, why = self.year + code[4:], "has the wrong year"
            if event not in self.known:
                return None
        if self.default.startswith(event) and self.default[len(event):].isdigit():
            event, why = self.default, why or "has no division number"
        if why:
            note = self.notes.setdefault((event, why), [line, 0, text.strip(), ""])
            note[1] += 1
            note[3] = text.strip()
        return event

    def problems(self):
        for (event, why), (line, count, first, last) in self.notes.items():
            codes = first if first == last else "%s to %s" % (first, last)
            yield line, "event code %s %s. Read as %s on %d row%s, starting here" % (codes, why, event, count, "" if count == 1 else "s")


def read(data, forms, default_event, year):
    """Turns the bytes of a CSV file into records. Raises FormError if the file isn't recognized."""
    rows = list(csv.reader(io.StringIO(decode(data), newline="")))
    rows = [(number, row) for number, row in enumerate(rows, 1) if any(cell.strip() for cell in row)]
    if not rows:
        raise FormError("The file is empty.")

    header = rows[0][1]
    form, has_event = _identify(header, forms)
    if form is None:
        raise FormError(_explain(header, forms))

    result = Import()
    events = _EventCodes(rows, default_event, year)
    for line, row in rows[1:]:
        # A sheet can hold rows from two versions of the form if each has its own header row
        new_form, new_has_event = _identify(row, forms)
        if new_form is not None:
            if new_form.kind != form.kind:
                raise FormError("Line %d starts %s data in a file of %s data. Split them into two files." % (line, new_form.kind, form.kind))
            form, has_event = new_form, new_has_event
            continue

        cells = row[1:] if has_event else row
        if not any(cell.strip() for cell in cells):
            continue  # only the event code is filled in
        cells = cells + [""] * (len(form.columns) - len(cells))
        extra = [cell.strip() for cell in cells[len(form.columns):] if cell.strip()]
        if extra:
            result.problems.append((line, "ignored extra cells past the last column: %s" % ", ".join(extra)))

        answers = {}
        for column, cell in zip(form.columns, cells):
            answers[column.name], problem = column.parse(cell)
            if problem:
                result.problems.append((line, "%s left blank: %s" % (column.name, problem)))

        needed = [f for f in (("Match", "Team") if form.kind == "match" else ("Team",)) if not answers[f]]
        if needed:
            result.skipped += 1
            result.problems.append((line, "ROW SKIPPED: no %s number" % " or ".join(n.lower() for n in needed)))
            continue
        event = events.read(row[0] if has_event else "", line)
        if event is None:
            result.skipped += 1
            result.problems.append((line, "ROW SKIPPED: event code '%s' isn't from %s" % (row[0].strip(), year)))
            continue

        if form.convert:
            form.convert(answers)
        result.records.append(
            {
                "kind": form.kind,
                "form": form.name,
                "event": event,
                "match": answers.pop("Match", None) or 0,
                "team": answers.pop("Team"),
                "robot": answers.pop("Robot", None) or "",
                "scouter": answers.pop("Scouter", None) or "",
                "comment": answers.pop("Comments", None) or "",
                "answers": answers,
                "line": line,
            }
        )
    result.problems = sorted([*events.problems(), *result.problems], key=lambda p: p[0])
    if not result.records:
        raise FormError("No usable rows were found.%s" % "".join("\n  line %d: %s" % p for p in result.problems[:10]))
    return result


def read_schedule(data):
    """
    Reads a typed match schedule: {match: {team: position}}. Returns None if the file is something else.
    The headings are Match, Red 1, Red 2, Red 3, Blue 1, Blue 2 and Blue 3, in any order.
    """
    rows = list(csv.reader(io.StringIO(decode(data), newline="")))
    header = [normalize(h) for h in rows[0]] if rows else []
    places = {color[0].upper() + n: color + n for color in ("red", "blue") for n in "123"}
    if not {"match", *places.values()} <= set(header):
        return None
    schedule = {}
    for line, row in enumerate(rows[1:], 2):
        cells = dict(zip(header, (cell.strip() for cell in row)))
        if not any(cells.values()):
            continue
        numbers = [cells.get(name, "") for name in ("match", *places.values())]
        if not all(n.isdigit() for n in numbers) or len(set(numbers[1:])) < 6:
            raise FormError("Line %d of the schedule needs a match number and six different teams." % line)
        schedule[int(numbers[0])] = {int(team): position for position, team in zip(places, numbers[1:])}
    if not schedule:
        raise FormError("The schedule has no matches.")
    return schedule


def _explain(header, forms):
    best = max(forms, key=lambda form: form.match_header(header)[1])
    has_event, good, _ = best.match_header(header)
    heading = header[good + has_event].strip() if good + has_event < len(header) else ""
    expected = best.columns[good].name if good < len(best.columns) else "nothing"
    return (
        "The header row doesn't match any form (%s).\nThe closest is %s: column %d is '%s' but that form has %s there."
        % (", ".join(form.name for form in forms), best.name, good + has_event + 1, heading or "blank", expected)
    )
