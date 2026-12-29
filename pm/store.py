"""One customer's private SQLite file: what was collected, and the list made from it.

Times are seconds since 1970, as in time.time(), also `until` of a snoozed item. `read_in` and `listed_in`
are no times but numbers of checks, see `start_check`.
"""
import hashlib
import json
import math
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

PARTS = ("waiting_on_you", "waiting_on_them", "to_do", "news")
CLOSED = ("done", "not_mine", "closed")
STATES = ("open", "snoozed") + CLOSED
WHO = ("pm", "rule", "me")
FIELDS = ("part", "summary", "draft", "state", "until", "group")
RECORD = ("source", "key", "thread", "kind", "author", "mine", "ts", "link", "text", "data")
DAY = 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY, source TEXT NOT NULL, key TEXT NOT NULL, thread TEXT NOT NULL, kind TEXT NOT NULL,
    author TEXT, mine INTEGER NOT NULL, ts REAL NOT NULL, link TEXT, text TEXT NOT NULL, data TEXT NOT NULL,
    hash TEXT NOT NULL, changed_at REAL NOT NULL, judged_at REAL, read_in INTEGER, UNIQUE (source, key));
CREATE INDEX IF NOT EXISTS records_thread ON records (thread);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY, part TEXT NOT NULL, "group" TEXT NOT NULL DEFAULT '', summary TEXT NOT NULL,
    draft TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'open', until REAL,
    closed_by TEXT NOT NULL DEFAULT '', closed_at REAL, thread TEXT NOT NULL,
    made_by TEXT NOT NULL, opened_at REAL NOT NULL, reopened_at REAL, listed_in INTEGER);
CREATE INDEX IF NOT EXISTS items_thread ON items (thread);
CREATE TABLE IF NOT EXISTS item_records (
    item_id INTEGER NOT NULL, record_id INTEGER NOT NULL, hash TEXT NOT NULL, PRIMARY KEY (item_id, record_id));
CREATE TABLE IF NOT EXISTS item_log (
    id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL, at REAL NOT NULL, by TEXT NOT NULL, change TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sources (
    name TEXT PRIMARY KEY, ok_at REAL, position TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
    failed_since REAL);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, at REAL NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def storable(value):
    """The same value with a "?" for every half character, such as an emoji that was cut in two: JSON can
    hold those and SQLite cannot."""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {storable(k): storable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [storable(v) for v in value]
    return value


def digest(record):
    """Changes when the text or the data of a record changes. It outlives the text."""
    return hashlib.sha256(json.dumps([record["text"], record["data"]], sort_keys=True).encode()).hexdigest()


def maker(by):
    """The rules and the PM each have their own items: "rule" or "pm"."""
    return "rule" if by == "rule" else "pm"


def as_record(row):
    r = {k: row[k] for k in RECORD}
    r["mine"], r["data"] = bool(r["mine"]), json.loads(r["data"])
    return r


class Store:
    """Belongs to the thread that made it: SQLite refuses it in another one. The server opens one per
    request and closes it."""

    def __init__(self, customer: dict):
        folder = Path(customer["dir"])
        folder.chmod(0o700)
        self.path = folder / "pm.db"
        try:        # only a new file: closing a descriptor of an open database drops this process's locks on it
            os.close(os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
        except FileExistsError:
            pass
        # SQLite gives a new -wal and -shm the mode of pm.db, so that one has to be right first
        for name in ("pm.db", "pm.db-wal", "pm.db-shm", "customer.json"):
            try:
                (folder / name).chmod(0o600)
            except FileNotFoundError:
                pass
        self.db = sqlite3.connect(str(self.path), timeout=10, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            self._use_wal()
            self.db.execute("PRAGMA secure_delete=ON")      # purged text is overwritten, not only unlinked
            self.db.executescript(SCHEMA)
        except BaseException:
            self.db.close()
            raise

    def _use_wal(self):
        """The server reads while a run writes. On a new file SQLite does not wait for another process
        that is doing the same, whatever the timeout, so this tries again."""
        deadline = time.monotonic() + 10
        while True:
            try:
                self.db.execute("PRAGMA journal_mode=WAL")
                return
            except sqlite3.OperationalError as e:
                if "locked" not in str(e) or time.monotonic() > deadline:
                    raise
                time.sleep(0.05)

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        """One transaction that has the write lock from its first read: a click in the page and a run
        cannot both decide on the same old state. Inside another one it is part of that one."""
        if self.db.in_transaction:
            yield
            return
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    # --- records

    def put(self, record: dict) -> str:
        """Save a record: "new", "changed" or "same". The record itself becomes what is saved (see
        `storable`), because the rules go on with it."""
        record.update(storable(record))
        new = digest(record)
        values = [record[k] for k in RECORD]
        values[RECORD.index("mine")] = int(bool(record["mine"]))
        values[RECORD.index("data")] = json.dumps(record["data"])
        values += [new, time.time(), None]            # new text is not judged yet
        with self.transaction():
            old = self.db.execute("SELECT id, hash, kind FROM records WHERE source = ? AND key = ?",
                                  (record["source"], record["key"])).fetchone()
            if old and old["hash"] == new:
                if old["kind"] != record["kind"]:       # a discussion was resolved or reopened
                    # with the text: a purged reply can have to be judged now
                    self.db.execute("UPDATE records SET kind = ?, text = ? WHERE id = ?",
                                    (record["kind"], record["text"], old["id"]))
                return "same"
            columns = RECORD + ("hash", "changed_at", "judged_at")
            if old:
                self.db.execute("UPDATE records SET %s WHERE id = ?" % ", ".join(c + " = ?" for c in columns),
                                values + [old["id"]])
                return "changed"
            self.db.execute("INSERT INTO records (%s) VALUES (%s)" % (", ".join(columns), ", ".join("?" * len(columns))),
                            values)
            return "new"

    def record(self, source, key) -> dict:
        row = self.db.execute("SELECT * FROM records WHERE source = ? AND key = ?", (source, key)).fetchone()
        return as_record(row) if row else None

    def records(self, thread=None, source=None) -> list:
        return [as_record(r) for r in self.db.execute(
            "SELECT * FROM records WHERE (?1 IS NULL OR thread = ?1) AND (?2 IS NULL OR source = ?2) ORDER BY ts, id",
            (thread, source))]

    def item_records(self, item_id) -> list:
        """What an item is about."""
        return [as_record(r) for r in self.db.execute(
            "SELECT r.* FROM records r JOIN item_records l ON l.record_id = r.id WHERE l.item_id = ? "
            "ORDER BY r.ts, r.id", (item_id,))]

    def unjudged(self) -> list:
        """Only messages: a "reply" counts as an answer of the user, and there is nothing to judge in it."""
        return [as_record(r) for r in self.db.execute(
            "SELECT * FROM records WHERE kind = 'message' AND judged_at IS NULL ORDER BY ts, id")]

    def mark_judged(self, records: list) -> None:
        with self.transaction():
            for r in records:       # the hash: a message edited since it was read has to be judged again
                self.db.execute("UPDATE records SET judged_at = ? WHERE source = ? AND key = ? AND hash = ? "
                                "AND judged_at IS NULL", (time.time(), r["source"], r["key"], digest(r)))

    def start_check(self) -> int:
        """The number of a new check: one round in which the PM judges what is new, in as many calls as that
        takes. Saved at once, so that a check that stops halfway does not share its number with the next."""
        with self.transaction():
            number = self.meta("check", 0) + 1
            self.set_meta("check", number)
        return number

    def mark_read(self, records: list) -> None:
        """The PM read these in this check. A record keeps its first number, also when it changes or is read
        again: an old message of the user does not become a new answer."""
        with self.transaction():
            self.db.executemany("UPDATE records SET read_in = ? WHERE source = ? AND key = ? AND read_in IS NULL",
                                [(self.meta("check"), r["source"], r["key"]) for r in records])

    def read_before(self, item_id) -> set:
        """(source, key) of the records on the thread of an item that the PM had read by the end of the check
        in which it last listed that item. Empty for an item of the rules. An answer in another thread is not in
        here: no call holds two threads, so the PM did not see that it belongs to this item."""
        return {(r["source"], r["key"]) for r in self.db.execute(
            "SELECT r.source, r.key FROM records r JOIN items i ON i.thread = r.thread "
            "WHERE i.id = ? AND r.read_in <= i.listed_in", (item_id,))}

    # --- items

    def add_item(self, part, summary, thread, records, draft="", by="pm", group="") -> int:
        """Put something on the list, and return its id. The rules (by="rule") and the PM never see each
        other's items here. Not always a new item:
        - an open or snoozed item in the same part about one of these records is updated;
        - when the user marked something on this thread done or not mine and has seen all the records
          (see _unseen), nothing changes;
        - when he has not, his closed item opens again if it is in the same part or about one of these
          records. Otherwise it stays closed and this is a new item."""
        fields = {"part": part, "summary": summary, "draft": draft, "group": group}
        with self.transaction():
            ids = [self._record_id(r) for r in records]
            item_id = self._live_item(part, thread, ids, maker(by))
            if item_id is None:
                closed, fits = self._closed_items(part, thread, ids, maker(by))
                if closed and not self._unseen(ids, closed):
                    return closed[0]["id"]
                if fits:
                    item_id, fields["state"] = closed[0]["id"], "open"
            if item_id is None:
                self._check(by, fields)
                item_id = self.db.execute(
                    'INSERT INTO items (part, summary, draft, "group", thread, made_by, opened_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?)',
                    (part, summary, draft, group, thread, maker(by), time.time())).lastrowid
                self._log(item_id, by, "added")
            else:
                self._update(item_id, by, fields)
            self._link(item_id, ids, by)
            return item_id

    def update_item(self, item_id, by, records=(), **fields) -> bool:
        """Change an item and link the records to it. The rules and the PM cannot change each other's
        items; only closing by a rule works on both. What the user marked done or not mine is his: for
        anyone else this does nothing and returns False, unless a record is new to him. Then the item opens
        again with these fields. A change that would close it is always refused."""
        with self.transaction():
            ids = [self._record_id(r) for r in records]
            item = self.db.execute("SELECT id, state, closed_at, made_by FROM items WHERE id = ?",
                                   (item_id,)).fetchone()
            closes = by == "rule" and fields == {"state": "closed"} and not ids
            if item and by != "me" and item["made_by"] != maker(by) and not closes:
                return False
            if item and by != "me" and item["state"] in ("done", "not_mine"):
                if fields.get("state") in CLOSED or not self._unseen(ids, [item]):
                    return False
                fields["state"] = "open"
            self._update(item_id, by, fields)
            self._link(item_id, ids, by)
            return True

    def items(self, now) -> list:
        """Open items, snoozed ones that are due, and what a rule closed in the last 7 days."""
        return self._items("""WHERE i.state = 'open' OR (i.state = 'snoozed' AND i.until <= ?)
               OR (i.closed_by = 'rule' AND i.closed_at >= ?) ORDER BY i.id""", (now, now - 7 * DAY))

    def closed_by_me(self, now, within) -> list:
        """What the user set to done, not mine or later in the last `within` seconds and is still so, the newest
        first, each with the time of that click as closed_at."""
        clicked = """(SELECT MAX(at) FROM item_log WHERE item_id = i.id AND by = 'me'
                      AND (change LIKE '%state=%' OR change LIKE '%until=%'))"""
        rows = self._items("""WHERE (i.state IN ('done', 'not_mine') OR (i.state = 'snoozed' AND i.until > ?))
               AND %s >= ? ORDER BY %s DESC, i.id DESC""" % (clicked, clicked), (now, now - within))
        for row in rows:
            row["closed_at"] = self.db.execute("SELECT " + clicked.replace("i.id", "?"), (row["id"],)).fetchone()[0]
        return rows

    def later(self, now) -> list:
        """The ids of what is put off and not due yet."""
        return [r[0] for r in self.db.execute("SELECT id FROM items WHERE state = 'snoozed' AND until > ? ORDER BY id", (now,))]

    def _items(self, where, values) -> list:
        """Items, each with the source, author, time and link of its newest record."""
        return [dict(r) for r in self.db.execute("""
            SELECT i.id, i.part, i."group", i.summary, i.draft, i.state, i.until, i.closed_by, i.closed_at, i.thread,
                   i.made_by, i.opened_at, i.reopened_at, r.source, r.author, r.ts, r.link
            FROM items i LEFT JOIN records r ON r.id = (
                SELECT n.id FROM records n JOIN item_records l ON l.record_id = n.id
                WHERE l.item_id = i.id ORDER BY n.ts DESC, n.id DESC LIMIT 1)
            """ + where, values)]

    def has_item(self, item_id) -> bool:
        return self.db.execute("SELECT 1 FROM items WHERE id = ?", (item_id,)).fetchone() is not None

    def messages(self, item_id, limit=5) -> list:
        """The newest records an item is about, oldest first. Those whose text was purged are left out."""
        rows = self.db.execute(
            "SELECT r.author, r.mine, r.ts, r.text, r.link FROM records r JOIN item_records l ON l.record_id = r.id "
            "WHERE l.item_id = ? AND r.text != '' ORDER BY r.ts DESC, r.id DESC LIMIT ?", (item_id, limit)).fetchall()
        return [{"author": r["author"], "mine": bool(r["mine"]), "at": r["ts"], "text": r["text"], "link": r["link"]}
                for r in reversed(rows)]

    def act(self, item_id, action, until=None) -> bool:
        """What the user clicked. False when it is not possible."""
        fields = {"done": {"state": "done"}, "not_mine": {"state": "not_mine"}, "reopen": {"state": "open"},
                  "snooze": {"state": "snoozed", "until": until}}.get(action)
        if not fields:
            return False
        try:
            self.update_item(item_id, "me", **fields)
        except ValueError:
            return False
        return True

    def _record_id(self, record):
        row = self.db.execute("SELECT id FROM records WHERE source = ? AND key = ?",
                              (record["source"], record["key"])).fetchone()
        if not row:
            raise ValueError("record %s %s is not in the store" % (record["source"], record["key"]))
        return row["id"]

    def _live_item(self, part, thread, record_ids, made_by):
        for row in self.db.execute("SELECT l.item_id, l.record_id FROM items i JOIN item_records l ON l.item_id = i.id "
                                   "WHERE i.thread = ? AND i.part = ? AND i.made_by = ? "
                                   "AND i.state IN ('open', 'snoozed') ORDER BY i.id", (thread, part, made_by)):
            if row["record_id"] in record_ids:
                return row["item_id"]
        return None

    def _closed_items(self, part, thread, record_ids, made_by):
        """What the user closed on this thread, the best match first: about one of these records, then in
        the same part, then the latest. Also whether that first one fits: it is one of the first two."""
        rows = self.db.execute("SELECT id, part, closed_at FROM items WHERE thread = ? AND made_by = ? "
                               "AND state IN ('done', 'not_mine')", (thread, made_by)).fetchall()
        about = {i["id"] for i in rows for r in record_ids if self.db.execute(
            "SELECT 1 FROM item_records WHERE item_id = ? AND record_id = ?", (i["id"], r)).fetchone()}
        rows.sort(key=lambda i: (i["id"] in about, i["part"] == part, i["closed_at"], i["id"]), reverse=True)
        return rows, bool(rows) and (rows[0]["id"] in about or rows[0]["part"] == part)

    def _unseen(self, record_ids, closed):
        """The records that are new to the user, given the items he closed. He has seen a record when it was
        linked to such an item or judged before he closed one, and it has not changed since, not even back
        to what it was. Its own time
        says nothing: a message can be sent before the click and collected after it."""
        def seen(record_id):
            rec = self.db.execute("SELECT hash, changed_at, judged_at FROM records WHERE id = ?",
                                  (record_id,)).fetchone()
            if rec["judged_at"] is not None and any(rec["judged_at"] < i["closed_at"] for i in closed):
                return True         # judged_at is cleared when the record changes
            return any(self.db.execute("SELECT 1 FROM item_records WHERE item_id = ? AND record_id = ? AND hash = ?",
                                       (i["id"], record_id, rec["hash"])).fetchone()
                       for i in closed if rec["changed_at"] <= i["closed_at"])
        return [r for r in record_ids if not seen(r)]

    def _link(self, item_id, record_ids, by):
        """Link records as they are now; the hash tells later whether they changed. When the PM does this it
        lists the item in this check."""
        self.db.executemany("INSERT OR REPLACE INTO item_records SELECT ?, id, hash FROM records WHERE id = ?",
                            [(item_id, r) for r in record_ids])
        if by == "pm" and record_ids:
            self.db.execute("UPDATE items SET listed_in = ? WHERE id = ?", (self.meta("check"), item_id))

    def _check(self, by, fields):
        until = fields.get("until")
        if by not in WHO:
            raise ValueError("unknown author of a change: %r" % (by,))
        if set(fields) - set(FIELDS):
            raise ValueError("unknown fields: %s" % ", ".join(sorted(set(fields) - set(FIELDS))))
        if fields.get("part", PARTS[0]) not in PARTS:
            raise ValueError("unknown part: %r" % (fields["part"],))
        if fields.get("state", STATES[0]) not in STATES:
            raise ValueError("unknown state: %r" % (fields["state"],))
        if until is not None and (isinstance(until, bool) or not isinstance(until, (int, float))
                                  or not math.isfinite(until)):
            raise ValueError("until must be a time")
        if fields.get("state") == "snoozed" and until is None:
            raise ValueError("a snoozed item needs a time")

    def _update(self, item_id, by, fields):
        self._check(by, fields)
        old = self.db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        if not old:
            raise ValueError("no item %r" % (item_id,))
        changed = {k: v for k, v in fields.items() if old[k] != v}
        if not changed:
            return
        # the log names the texts that changed but does not repeat them, or they would outlive the purge
        change = ", ".join(k if k in ("summary", "draft") else "%s=%s" % (k, changed[k]) for k in FIELDS if k in changed)
        if "state" in changed:
            closing = changed["state"] in CLOSED
            changed.update(closed_by=by if closing else "", closed_at=time.time() if closing else None)
            if changed["state"] != "snoozed":
                changed["until"] = None
            if changed["state"] == "open":
                changed["opened_at"] = time.time()
                if by == "me":
                    changed["reopened_at"] = changed["opened_at"]
        self.db.execute("UPDATE items SET %s WHERE id = ?" % ", ".join('"%s" = ?' % k for k in changed),
                        list(changed.values()) + [item_id])
        self._log(item_id, by, change)

    def _log(self, item_id, by, change):
        self.db.execute("INSERT INTO item_log (item_id, at, by, change) VALUES (?, ?, ?, ?)",
                        (item_id, time.time(), by, change))

    # --- sources, runs and small values

    def set_meta(self, key, value) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, json.dumps(value)))

    def meta(self, key, default=None):
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def source_ok(self, name, position, now) -> None:
        self.db.execute("INSERT OR REPLACE INTO sources (name, ok_at, position) VALUES (?, ?, ?)", (name, now, position))

    def source_failed(self, name, error, now, position=None) -> None:
        """position: only when the source learned something for the next run."""
        with self.transaction():
            self.db.execute("INSERT OR IGNORE INTO sources (name) VALUES (?)", (name,))
            self.db.execute("UPDATE sources SET error = ?, failed_since = COALESCE(failed_since, ?), "
                            "position = COALESCE(?, position) WHERE name = ?", (error, now, position, name))

    def sources(self) -> dict:
        return {r["name"]: {k: r[k] for k in ("ok_at", "position", "error", "failed_since")}
                for r in self.db.execute("SELECT * FROM sources ORDER BY name")}

    def add_run(self, at=None, **fields) -> None:
        """at: when the run started."""
        self.db.execute("INSERT INTO runs (at, data) VALUES (?, ?)", (time.time() if at is None else at, json.dumps(fields)))

    def last_run(self, worked=False) -> dict:
        """The last complete run: what add_run got, and "at". Empty when there is none.
        worked: only a run in which a source worked."""
        for row in self.db.execute("SELECT at, data FROM runs ORDER BY id DESC"):
            run = json.loads(row["data"])
            if not run.get("error") and not (worked and run.get("no_source")):
                return {**run, "at": row["at"]}
        return {}

    def purge(self, now) -> None:
        """Remove the text of what was closed 30 days ago, of messages that were judged 30 days ago and
        never became an item, and of replies collected 30 days ago. The record and its hash stay, so that it
        is not collected again. Text that another item still needs, or that is not judged yet, stays too."""
        before = now - 30 * DAY
        with self.transaction():
            self.db.execute("UPDATE items SET draft = '' WHERE closed_at <= ? AND draft != ''", (before,))
            self.db.execute("""
                UPDATE records SET text = '' WHERE text != '' AND (kind != 'message' OR judged_at IS NOT NULL)
                AND (id IN (SELECT record_id FROM item_records) OR judged_at <= ?
                     OR (kind = 'reply' AND changed_at <= ?))
                AND id NOT IN (SELECT l.record_id FROM item_records l JOIN items i ON i.id = l.item_id
                               WHERE i.closed_at IS NULL OR i.closed_at > ?)""", (before, before, before))
