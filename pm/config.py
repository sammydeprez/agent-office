"""A customer's private settings, and its secrets.

Each customer has a folder ~/.agent-office/customers/<id>/ with a customer.json. Secrets are not
in there: they are in the macOS Keychain, as "agent-office-<id>-<name>".
"""
import json
import re
import subprocess
from pathlib import Path

BASE = Path.home() / ".agent-office" / "customers"
LEVELS = ("read", "draft")
DEFAULTS = {"level": "read", "me": {}, "sources": {}, "run_at": "07:30", "model": "sonnet", "budget_usd": 0.50}
ID = re.compile(r"[a-z0-9-]{1,30}")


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
    if isinstance(budget, bool) or not isinstance(budget, (int, float)) or not budget > 0:
        return "budget_usd must be a number above 0"
    return ""


def load(customer: str, base: Path = BASE) -> dict:
    check_id(customer)
    folder = Path(base) / customer
    try:
        user = json.loads((folder / "customer.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError("cannot read customer.json of %s: %s" % (customer, e))
    if not isinstance(user, dict):
        raise ConfigError("customer.json of %s must be an object" % customer)
    cfg = {**json.loads(json.dumps(DEFAULTS)), **user, "id": customer, "dir": folder}
    wrong = problem(cfg)
    if wrong:
        raise ConfigError("customer.json of %s: %s" % (customer, wrong))
    return cfg


def customers(base: Path = BASE) -> list:
    """Every customer with valid settings, by name."""
    found = []
    for path in Path(base).glob("*/customer.json"):
        try:
            found.append(load(path.parent.name, base))
        except ConfigError:
            continue
    return sorted(found, key=lambda c: c["name"].lower())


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
