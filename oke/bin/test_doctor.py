import json
import os
import unittest
from unittest import mock

import core
import doctor
import watch
import work
from test_launch import LaunchBase

KEY = "superpowers@claude-plugins-official"


class TestDoctor(LaunchBase):
    def setUp(self):
        super(TestDoctor, self).setUp()
        self.repo = self.git_repo("r")
        self.trust(self.repo)

    def trust(self, *folders):
        with open(os.path.join(self.cfg, ".claude.json"), "w") as f:
            json.dump({"projects": dict((p, {"hasTrustDialogAccepted": True}) for p in folders)}, f)

    def version(self, text):
        with open(os.path.join(self.claude_dir, "version"), "w") as f:
            f.write(text)

    def found(self, level):
        return [(text, fix or "") for l, text, fix in doctor.checks(self.repo) if l == level]

    def fails_with(self, word, fix=""):
        got = self.found("FAIL")
        self.assertEqual(len(got), 1, got)
        self.assertIn(word, got[0][0])
        self.assertIn(fix, got[0][1])

    def test_all_well(self):
        self.assertEqual(self.found("FAIL"), [])
        self.assertTrue(any("2.1.358" in text for text, _ in self.found("ok")))
        notes = " ".join(text + fix for text, fix in self.found("note"))
        self.assertIn("in the background", notes)
        self.assertIn("/oke:orchestrate", notes)

    def test_nothing_is_changed_and_the_exit_code(self):
        before = sorted(os.listdir(self.home))
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(self.repo)
        self.assertEqual(self.cli("doctor"), 0, self.err)
        self.assertEqual(sorted(os.listdir(self.home)), before)
        self.plugins({})
        self.assertEqual(self.cli("doctor"), 1)
        self.assertIn("FAIL  superpowers", self.out)
        self.assertIn("\n      claude plugin install superpowers@claude-plugins-official", self.out)

    def test_superpowers(self):
        self.plugins({})
        self.fails_with("superpowers", "claude plugin install superpowers@claude-plugins-official")

    def project_install(self, name, scope="project"):
        self.plugins({KEY: [{"scope": scope, "projectPath": self.repo, "installPath": self.path("sp")}]})
        put = os.path.join(self.repo, ".claude", name)
        os.makedirs(os.path.dirname(put))
        with open(put, "w") as f:
            json.dump({"enabledPlugins": {KEY: True}}, f)

    def test_superpowers_on_in_this_folder_only(self):
        self.project_install("settings.local.json", "local")  # a new worktree has only what is committed
        self.fails_with("in this folder only", "claude plugin install")

    def test_superpowers_of_the_project_from_a_subfolder(self):
        self.project_install("settings.json")
        core.git("-C", self.repo, "add", "-A")
        self.assertEqual(core.git("-C", self.repo, "commit", "-qm", "settings")[0], 0)
        os.mkdir(os.path.join(self.repo, "sub"))
        self.assertEqual([c for c in doctor.checks(os.path.join(self.repo, "sub")) if c[0] == "FAIL"], [])

    def test_no_git_and_a_project_install(self):
        self.project_install("settings.json")
        os.environ["PATH"] = self.path("nothing")
        self.fails_with("git")

    def test_a_home_not_there_yet_is_not_made(self):
        os.environ["OKE_HOME"] = os.path.join(self.path("later"), "oke")
        self.assertEqual(self.found("FAIL"), [])
        self.assertFalse(os.path.exists(self.path("later")))

    def test_claude_too_old_unreadable_or_missing(self):
        self.version("2.1.99 (Claude Code)")
        self.fails_with("2.1.99", "claude update")
        self.version("2.2.0 (Claude Code)")
        self.assertEqual(self.found("FAIL"), [])
        self.version("who knows")
        self.fails_with("version")
        os.environ["OKE_CLAUDE"] = json.dumps([self.path("no-claude")])
        self.fails_with("Claude Code")

    def test_git_missing(self):
        with mock.patch.object(doctor.core, "git", side_effect=OSError("no git")):
            self.assertTrue(any("git" in text for text, _ in self.found("FAIL")))

    def test_a_home_that_cannot_be_written(self):
        with mock.patch.object(doctor.tempfile, "TemporaryFile", side_effect=OSError("read-only")):
            self.assertTrue(any(self.home in text for text, _ in self.found("FAIL")))

    def test_settings_and_records(self):
        with open(os.path.join(self.home, "config.json"), "w") as f:
            f.write('{"them": 1}')
        self.assertTrue(any("them" in text for text, _ in self.found("note")))
        self.assertEqual(self.found("FAIL"), [])  # a wrong setting never stops OKe
        with open(work.work_path(), "w") as f:
            f.write("{broken")
        self.fails_with("work.json")

    def test_a_repository_not_trusted(self):
        self.trust()
        self.fails_with("trust", "Yes, I trust this folder")
        self.fake_herdr({})  # OKe answers the dialog of its own worktree there
        self.assertEqual(self.found("FAIL"), [])

    def test_messages_to_adopted_sessions(self):
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            json.dump({"crossSessionInbound": "hold"}, f)
        self.assertTrue(any("crossSessionInbound" in text for text, _ in self.found("note")))

    def test_a_watching_orchestrator(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-o"
        work.orchestrate()
        watch.beat("s-o")
        self.assertIn("an orchestrator is watching", [text for text, _ in self.found("ok")])


if __name__ == "__main__":
    unittest.main()
