"""The boards: tables with a ticket and a status in the .agent-work/board.md files of a customer.

A row is a record of kind "board": key is the ticket key, data has "status" (the cell as written)
and "path" (the board file). The run makes the rows of rules.board_differences from these.

A board that cannot be read, or has no such table, is named in meta "board_problems" as
{"path", "error"}; the other boards still count. A folder that is another customer's, because he lists a
longer one around it, is not even looked into.
"""
import os
import re

from pm import config
from pm.http import SourceError

SKIP = ("node_modules", "vendor", "venv", "__pycache__")        # and every hidden folder
KEY = re.compile(r"\b[A-Z][A-Z0-9_]{0,19}-[0-9]{1,9}\b")


def collect(customer: dict, position: str, now: float, known: tuple = ()) -> tuple:
    records, problems = {}, []
    for path in _boards(customer):
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
            changed = os.path.getmtime(path)
        except (OSError, UnicodeError):
            problems.append({"path": path, "error": "cannot read the board"})
            continue
        rows = _rows(text)
        if rows is None:
            problems.append({"path": path, "error": "no table with a Ticket and a Status column"})
            continue
        for key, status in rows:        # the same row in two tables is one row
            records[(path, key, status)] = {
                "source": "boards", "key": key, "thread": "%s#%s" % (path, key), "kind": "board", "author": "",
                "mine": False, "ts": changed, "link": None, "text": status, "data": {"status": status, "path": path}}
    return list(records.values()), str(now), {"board_problems": problems}


def _boards(customer):
    """Every board under the folders of this customer, also one that is out of reach: reading it then says so.
    A folder that cannot be read is an error, not an empty one."""
    def fail(error):
        raise SourceError("cannot read the folder %s" % error.filename)

    everyone = config.customers(customer["dir"].parent)

    def his(path, folder, real):            # as written, and where a link in the listed folder leads
        return all(config.owner(os.path.normpath(p), everyone) in ("", customer["id"])
                   for p in (path, os.path.join(real, os.path.relpath(path, folder))))

    found = {}
    for folder in customer["folders"]:
        real = os.path.realpath(folder)
        if not his(folder, folder, real):
            continue
        for root, dirs, _ in os.walk(folder, onerror=fail):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP and his(os.path.join(root, d), folder, real))
            path = os.path.join(root, ".agent-work", "board.md")
            try:
                os.stat(path)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError:
                pass
            found[path] = True
    return list(found)


def _cells(line):
    line = line.strip()
    if not line.startswith("|"):
        return None
    cells = re.split(r"(?<!\\)\|", line[1:])
    if cells and not cells[-1].strip():
        cells.pop()
    return [c.strip() for c in cells]


def _rows(text):
    """(key, status) of every row of every ticket table, or None when there is no such table."""
    found, table, columns, header, fenced = [], False, None, None, False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        cells = None if fenced else _cells(line)
        if cells is None:
            columns = header = None
        elif columns:
            ticket, status = columns
            key = KEY.search(cells[ticket]) if ticket < len(cells) else None
            if key:
                found.append((key.group(0), cells[status] if status < len(cells) else ""))
        elif header and all(re.fullmatch(r":?-+:?", c) for c in cells):
            names = [c.strip("*_` ").lower() for c in header]
            status = next((i for i, name in enumerate(names) if "status" in name), None)
            if "ticket" in names and status is not None:
                columns, table = (names.index("ticket"), status), True
            header = None
        else:
            header = cells
    return found if table else None
