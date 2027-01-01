"""A customer's private settings, and its secrets.

Each customer has a folder ~/.agent-office/customers/<id>/ with a customer.json. Secrets are not
in there: they are in the macOS Keychain, as "agent-office-<id>-<name>".
"""
import fcntl
import getpass
import json
import os
import re
import subprocess
from pathlib import Path

BASE = Path.home() / ".agent-office" / "customers"
LEVELS = ("read", "draft")
DEFAULTS = {"level": "read", "me": {}, "sources": {}, "run_at": "07:30", "model": "sonnet", "budget_usd": 0.50}
ID = re.compile(r"[a-z0-9-]{1,30}")
# source -> name of the secret it needs, see `secret`
SECRETS = {"jira": "jira", "gitlab": "gitlab", "slack": "composio", "devcenter": "devcenter",
           "github": "github"}
# every source that can be set up, apart from the boards; Azure DevOps needs no secret: `az` signs it in
KNOWN = ("jira", "devcenter", "gitlab", "github", "azure", "slack")
# where the id of a source is not how it reads
NAMES = {"azure": "Azure DevOps", "devcenter": "Dev Center", "github": "GitHub"}


class ConfigError(Exception):
    """Something is wrong with the settings. Its text never holds a secret."""


def check_id(value, what="customer id"):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ConfigError("not a valid %s: %r" % (what, value))


def problem(cfg):
    """What is wrong with these settings, or an empty string."""
    folders, budget = cfg.get("folders"), cfg["budget_usd"]
    if not isinstance(cfg.get("name"), str) or not cfg["name"].strip():
        return "name is missing"
    if not isinstance(folders, list) or not all(isinstance(f, str) and f.startswith("/") for f in folders):
        return "folders must be a list of absolute paths"
    if cfg["level"] not in LEVELS:
        return "level must be one of: " + ", ".join(LEVELS)
    if not isinstance(cfg["me"], dict) or not isinstance(cfg["sources"], dict):
        return "me and sources must be objects"
    if not isinstance(cfg["run_at"], str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", cfg["run_at"]):
        return "run_at must be a time such as 07:30"
    if not isinstance(cfg["model"], str) or not cfg["model"]:
        return "model is missing"
    if isinstance(budget, bool) or not isinstance(budget, (int, float)) or not 0 < budget < float("inf"):
        return "budget_usd must be a number above 0"
    return ""


def load(customer: str, base: Path = BASE) -> dict:
    check_id(customer)
    folder = Path(base) / customer
    try:
        user = json.loads((folder / "customer.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as e:
        raise ConfigError("cannot read customer.json of %s: %s" % (customer, e))
    if not isinstance(user, dict):
        raise ConfigError("customer.json of %s must be an object" % customer)
    cfg = {**json.loads(json.dumps(DEFAULTS)), **user, "id": customer, "dir": folder}
    wrong = problem(cfg)
    if wrong:
        raise ConfigError("customer.json of %s: %s" % (customer, wrong))
    try:        # sessions and workspaces have real paths, and a listed folder can be reached through a link
        cfg["real_folders"] = [os.path.realpath(f) for f in cfg["folders"]]
    except ValueError:          # a path that cannot exist, which newer Pythons refuse
        cfg["real_folders"] = []
    return cfg


def files(base: Path = BASE) -> list:
    """The customer.json of every customer, also one that cannot be read. A folder without one is no customer."""
    found = []
    try:
        for folder in sorted(Path(base).iterdir()):
            try:
                os.lstat(folder / "customer.json")
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError:
                pass                # `load` says what is wrong
            found.append(folder / "customer.json")
    except OSError:
        pass                        # no customers yet
    return found


def load_all(base: Path = BASE) -> tuple:
    """(every customer with valid settings, by name; {"id", "error"} of every other one, by id)"""
    found, broken = [], []
    for path in files(base):
        try:
            found.append(load(path.parent.name, base))
        except ConfigError as e:
            broken.append({"id": path.parent.name, "error": str(e)})
    return sorted(found, key=lambda c: c["name"].lower()), sorted(broken, key=lambda b: b["id"])


def customers(base: Path = BASE) -> list:
    """Every customer with valid settings, by name."""
    return load_all(base)[0]


def listed_folders(configs: list) -> list:
    """[(customer id, folder)] as written in each customer.json, and then where the links among them lead."""
    return [(c["id"], os.path.normpath(f)) for key in ("folders", "real_folders") for c in configs for f in c.get(key, ())]


def owner(path: str, configs: list) -> str:
    """The id of the customer who lists the longest folder around this path, or "" when nobody lists one."""
    best, found = -1, ""
    for customer, folder in listed_folders(configs):
        if (path == folder or path.startswith(folder.rstrip("/") + "/")) and len(folder) > best:
            best, found = len(folder), customer
    return found


def secret(customer: str, name: str) -> str:
    check_id(customer)
    check_id(name, "secret name")
    service = "agent-office-%s-%s" % (customer, name)
    try:
        done = subprocess.run(["security", "find-generic-password", "-s", service, "-w"],
                              stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        done = None                 # raised below, so that the error does not carry the command's output
    if done is None or done.returncode:
        raise ConfigError("cannot read %s from the Keychain" % service)
    value = done.stdout.strip()
    if not value:
        raise ConfigError("%s is empty in the Keychain" % service)
    return value


def save_secret(customer: str, name: str, value: str) -> None:
    """Puts it in the Keychain, over what is there. The value goes in on standard input: other programs on this
    computer can see the arguments of a command."""
    check_id(customer)
    check_id(name, "secret name")
    service = "agent-office-%s-%s" % (customer, name)
    user = getpass.getuser()
    command = "add-generic-password -U -a %s -s %s -w %s\n" % tuple(
        '"%s"' % text.replace("\\", "\\\\").replace('"', '\\"') for text in (user, service, value))
    saved = False
    if value.isascii() and value.isprintable() and user.isprintable() and len(command) < 4000:         # `security -i` cuts a longer line
        try:
            subprocess.run(["security", "-i"], input=command, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
            saved = secret(customer, name) == value         # how it ends says little: it is asked back
        except (OSError, subprocess.TimeoutExpired, ConfigError):
            pass                    # raised below, so that the error does not carry the value
    if not saved:
        raise ConfigError("cannot save %s in the Keychain" % service)


def lock(customer: dict) -> int:
    """The lock of a run for this customer, as an open file: closing it gives it back, and so does the end of
    this process, however it ends. BlockingIOError when another one has it."""
    held = os.open(str(customer["dir"] / "run.lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        os.close(held)
        raise
    return held


def has_secret(customer: str, name: str):
    """True when the Keychain has this entry, False when it has not, None when that could not be checked.
    Without -w the secret itself is not read."""
    check_id(customer)
    check_id(name, "secret name")
    try:
        code = subprocess.run(["security", "find-generic-password", "-s", "agent-office-%s-%s" % (customer, name)],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {0: True, 44: False}.get(code)       # 44: there is no such entry
