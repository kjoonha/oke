# -*- coding: utf-8 -*-
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import cli
import config
import hooks

BIN = os.path.dirname(os.path.abspath(config.__file__))


class ConfigBase(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="oke-config-")
        self.addCleanup(shutil.rmtree, self.home, True)
        before = os.environ.get("OKE_HOME")
        self.addCleanup(lambda: os.environ.pop("OKE_HOME", None) if before is None
                        else os.environ.__setitem__("OKE_HOME", before))
        os.environ["OKE_HOME"] = self.home

    def put(self, text):
        with io.open(os.path.join(self.home, "config.json"), "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode("utf-8"))

    def one_problem(self):
        found = config.problems()
        self.assertEqual(len(found), 1, found)
        self.assertIn(os.path.join(self.home, "config.json"), found[0])
        return found[0]


class TestConfig(ConfigBase):
    def test_no_file_is_no_problem(self):
        self.assertEqual((config.load(), config.problems()), (config.DEFAULTS, []))

    def test_every_default_and_every_documented_value_is_fine(self):
        self.put(json.dumps(config.DEFAULTS))
        self.assertEqual(config.problems(), [])
        for key, values in (("theme", config.THEMES), ("band_mascot", config.MASCOTS), ("band_size", config.BAND_SIZES),
                            ("diff_tool", config.TOOLS + (["code", "--diff", "{base}", "{commit}"],)),
                            ("ask_wait_seconds", (0, 0.5, 300, 100000)), ("permission_mode", (None, "plan", "auto", "default"))):
            for value in values:
                self.put(json.dumps({key: value}))
                self.assertEqual((config.load()[key], config.problems()), (value, []))

    def test_a_file_that_is_not_json_names_the_line_and_leaves_the_defaults(self):
        self.put('{\n  "theme": "light"\n  "band_size": "small"\n}\n')
        self.assertEqual(config.load(), config.DEFAULTS)
        said = self.one_problem()
        self.assertIn("not valid JSON near line 3", said)
        self.assertIn("defaults", said)

    def test_a_file_that_is_no_object_or_no_utf8(self):
        for text in (u"[]", u"", u'{"theme": "light"}'.encode("utf-16")):  # PowerShell 5's > writes UTF-16
            self.put(text)
            self.assertEqual(config.load(), config.DEFAULTS)
            self.one_problem()

    def test_an_unknown_setting_is_named_and_the_others_hold(self):
        self.put('{"them": "light", "band_size": "small"}')
        self.assertEqual(config.load(), dict(config.DEFAULTS, band_size="small"))
        self.assertIn('unknown setting "them"', self.one_problem())

    def test_a_wrong_value_falls_back_alone(self):
        for key, value in (("ask_wait_seconds", "5m"), ("ask_wait_seconds", True), ("ask_wait_seconds", -1),
                           ("permission_mode", 3), ("permission_mode", "yolo"), ("band_size", "huge"), ("band_mascot", ["cat"]),
                           ("theme", u"größer"), ("diff_tool", "git-gui"), ("diff_tool", []), ("diff_tool", ["x", 1])):
            self.put(json.dumps({key: value, "unrelated": 1}))
            self.assertEqual(config.load(), config.DEFAULTS)
            found = [p for p in config.problems() if '"%s"' % key in p]
            self.assertEqual(len(found), 1, (key, value))
            self.assertIn(json.dumps(value, ensure_ascii=False), found[0])

    def test_a_wait_that_is_no_number_does_not_stop_a_hook(self):
        self.put('{"ask_wait_seconds": "5m"}')
        self.assertEqual(hooks.wait_seconds(), 300)


class TestSaid(ConfigBase):
    def hook(self):
        p = subprocess.run([sys.executable, os.path.join(BIN, "oke.py"), "hook", "session-start"],
                           input=b'{"hook_event_name": "SessionStart", "source": "startup"}',
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual((p.returncode, p.stderr), (0, b""))
        return p.stdout.decode("utf-8")

    def test_a_session_start_says_each_problem_to_the_person(self):
        self.put(u'{"them": 1, "theme": "größer"}')
        out = json.loads(self.hook())
        self.assertEqual(list(out), ["systemMessage"])  # the person's, not the model's
        lines = out["systemMessage"].split("\n")
        self.assertEqual([line[:5] for line in lines], ["OKe: "] * 2)
        self.assertIn(u"größer", out["systemMessage"])

    def test_a_session_start_says_nothing_when_all_is_well(self):
        self.assertEqual(self.hook(), "")

    def command(self, tty):
        err = io.StringIO()
        err.isatty = lambda: tty
        was = sys.stderr, sys.stdout
        sys.stderr, sys.stdout = err, io.StringIO()
        try:
            self.assertEqual(cli.main(["where"]), 0)
        finally:
            sys.stderr, sys.stdout = was
        return err.getvalue()

    def test_a_command_in_a_terminal_says_it_too(self):
        self.put('{"them": 1}')
        self.assertIn('unknown setting "them"', self.command(tty=True))
        self.assertEqual(self.command(tty=False), "")  # the board reads stderr as why a command failed


if __name__ == "__main__":
    unittest.main()
