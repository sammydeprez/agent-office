"""Tests of the page. Its JavaScript is tried with node, and these are skipped without it."""

import re
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


def colours():
    """{"light": {name: "#rrggbb"}, "dark": {...}} from the variables of ui/style.css."""
    found = re.findall(r"--([a-z]+): light-dark\((#[0-9a-f]{6}), (#[0-9a-f]{6})\);", (HERE / "ui" / "style.css").read_text())
    return {look: {name: pair[i] for name, *pair in found} for i, look in enumerate(("light", "dark"))}


def contrast(one, other):
    def light(colour):
        parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        return sum(w * (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4) for w, c in zip((0.2126, 0.7152, 0.0722), parts))
    high, low = sorted((light(one), light(other)), reverse=True)
    return (high + 0.05) / (low + 0.05)


# (what is drawn, on what, at least): text 4.5, marks 3.0
PAIRS = [(text, ground, 4.5) for text in ("ink", "mid", "blue", "red") for ground in ("bg", "up", "hi")] + [
    ("go", "bg", 4.5), ("go", "up", 4.5), ("on", "acc", 4.5), ("on", "room", 4.5), ("selink", "sel", 4.5), ("selmid", "sel", 4.5),
    ("onred", "red", 4.5), ("bg", "ink", 4.5), ("red", "bg", 3.0), ("red", "up", 3.0), ("dot", "bg", 3.0), ("go", "bg", 3.0),
    ("seldot", "sel", 3.0), ("blue", "bg", 3.0)]


class LookTest(unittest.TestCase):
    def test_contrast_of_every_colour_pair(self):
        for look, c in colours().items():
            self.assertGreater(len(c), 12, look)
            for one, ground, least in PAIRS:
                with self.subTest(look=look, one=one, ground=ground):
                    self.assertGreaterEqual(contrast(c[one], c[ground]), least)

    def test_the_page_asks_nothing_of_another_host(self):
        for f in [HERE / "index.html", *(HERE / "ui").glob("*")]:
            with self.subTest(file=f.name):
                found = re.findall(r"""(?:\b(?:src|href)\s*[=:]\s*|url\(\s*|\bfrom\s+|\bimport\s*\(?\s*)["']?https?://""", f.read_text())
                self.assertEqual(found, [])

    def test_nothing_is_put_in_as_markup(self):
        """Names, summaries and screens come from other people: h() and textContent are the only ways in."""
        for f in [HERE / "index.html", HERE / "followups.js", HERE / "office3d.js", *(HERE / "ui").glob("*.js")]:
            with self.subTest(file=f.name):
                self.assertEqual(re.findall(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|DOMParser|srcdoc", f.read_text()), [])


class TouchTest(unittest.TestCase):
    """The rules of ui/style.css that every view relies on with a finger."""

    def test_the_shared_rules_for_a_finger(self):
        css = (HERE / "ui" / "style.css").read_text()
        for rule in (r"input, select, textarea \{ font-size: 16px !important; \}", r":active:not\(:disabled\)[^{]*\{ opacity",
                     r"touch-action: manipulation", r"overscroll-behavior: contain", r"button[^{]*\{ min-width: 44px"):
            with self.subTest(rule=rule):
                self.assertRegex(css, rule)
        self.assertIn('addEventListener("touchstart"', (HERE / "ui" / "app.js").read_text())     # iOS shows :active only then


def node_version():
    """The major version of node, or 0 without it."""
    if not shutil.which("node"):
        return 0
    return int(subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=30).stdout.lstrip("v").split(".")[0])


@unittest.skipUnless(node_version() >= 18, "node 18 or newer is not installed")
class NodeTest(unittest.TestCase):
    def node(self, file):
        # the file runs its own tests: that works on every node that has node:test
        done = subprocess.run(["node", file], cwd=HERE, capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_followups(self):
        self.node("tests/followups.test.mjs")

    def test_inbox(self):
        self.node("tests/inbox.test.mjs")

    def test_work(self):
        self.node("tests/work.test.mjs")

    def test_office(self):
        self.node("tests/office.test.mjs")

    def test_views(self):
        self.node("tests/views.test.mjs")


if __name__ == "__main__":
    unittest.main()
