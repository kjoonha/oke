import io
import json
import os
import sys
import subprocess
import threading
import time
import unittest

import held
import hooks
import work
from test_hooks import HookBase, QUESTIONS


def log_lines(name):
    with io.open(os.path.join(work.session_dir(name), "log.jsonl"), encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


class TestOrchestrate(HookBase):
    def test_orchestrate_replaces_previous(self):
        self.session()
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-new"
        os.environ["HERDR_PANE_ID"] = "p-7"
        self.assertEqual(self.cli("orchestrate"), 0)
        got = json.loads(self.out)
        self.assertEqual(got["orchestrator"]["session"], "s-new")
        self.assertEqual(got["orchestrator"]["pane"], "p-7")
        self.assertEqual(got["sessions"], [{"name": "alpha", "answer": True, "ship": False}])
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-newer"
        os.environ.pop("HERDR_PANE_ID")
        self.cli("orchestrate")
        orch = work.load_work()["orchestrator"]
        self.assertEqual(orch["session"], "s-newer")
        self.assertIsNone(orch.get("pane"))

    def test_orchestrate_needs_a_session(self):
        self.assertEqual(self.cli("orchestrate"), 1)
        self.assertIn("inside a Claude Code session", self.err)

    def test_orchestrate_refused_in_a_work_session(self):
        self.session()
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-alpha"
        os.environ["OKE_WORK"] = "alpha"
        self.assertEqual(self.cli("orchestrate"), 1)
        self.assertIn("work session", self.err)
        self.assertEqual(work.load_work()["orchestrator"]["session"], "s-o")

    def test_the_old_watch_no_longer_counts(self):
        self.session()  # s-o's watch beats
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-new"
        self.cli("orchestrate")
        import watch
        self.assertFalse(watch.watching())


class TestAnswer(HookBase):
    def test_the_log_says_what_was_answered(self):
        self.session()
        a = held.open_ask("alpha", "permission", {"tool_name": "Bash", "tool_input": {"command": "npm i x"}})
        self.cli("answer", "alpha", "--ask", a, "--", "allow")
        b = held.open_ask("alpha", "question", {"questions": QUESTIONS[:1]})
        self.cli("answer", "alpha", "--ask", b, "--release")
        first, second = log_lines("alpha")
        self.assertEqual((first["kind"], first["about"], first["text"]), ("permission", "Bash: npm i x", "allow"))
        self.assertEqual((second["kind"], second["about"], second["release"]),
                         ("question", QUESTIONS[0]["question"], True))

    def test_answers_a_held_question_or_permission(self):
        self.session()
        a = held.open_ask("alpha", "question", {"questions": QUESTIONS[:1]})
        self.assertEqual(self.cli("answer", "alpha", "--ask", a, "--", "Blue"), 0, self.err)
        self.assertEqual(held.read_answer("alpha", a), {"answers": {u"Welche Farbe für Knöpfe?": "Blue"}})
        b = held.open_ask("alpha", "question", {"questions": QUESTIONS})
        self.assertEqual(self.cli("answer", "alpha", "--ask", b, "--", "Blue"), 1)
        self.assertIn("--json", self.err)
        self.assertIsNone(held.read_answer("alpha", b))
        self.cli("answer", "alpha", "--ask", b, "--json", "--",
                 json.dumps({u"Welche Farbe für Knöpfe?": "Red", "Which toppings?": ["Ham", "Cheese"]}, ensure_ascii=False))
        self.assertEqual(held.read_answer("alpha", b)["answers"]["Which toppings?"], "Ham, Cheese")
        p = held.open_ask("alpha", "permission", {})
        self.cli("answer", "alpha", "--ask", p, "--", "deny: no way")
        self.assertEqual(held.read_answer("alpha", p), {"behavior": "deny", "message": "no way"})
        q = held.open_ask("alpha", "permission", {})
        self.cli("answer", "alpha", "--ask", q, "--", "allow")
        self.assertEqual(held.read_answer("alpha", q), {"behavior": "allow"})
        r = held.open_ask("alpha", "permission", {})
        self.assertEqual(self.cli("answer", "alpha", "--ask", r, "--", "maybe"), 1)
        self.assertIn("allow or deny", self.err)

    def test_only_the_first_dashes_end_the_options(self):
        self.session()
        a = held.open_ask("alpha", "question", {"questions": QUESTIONS[:1]})
        self.assertEqual(self.cli("answer", "alpha", "--ask", a, "--", "--", "keep", "--json"), 0, self.err)
        self.assertEqual(held.read_answer("alpha", a), {"answers": {u"Welche Farbe für Knöpfe?": "-- keep --json"}})

    def test_an_answer_to_an_ask_of_a_gone_hook_fails(self):
        self.session()
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        ask = held.open_ask("alpha", "permission", {"tool_name": "Bash"}, pid=p.pid)
        self.assertEqual(self.cli("answer", "alpha", "--ask", ask, "--", "allow"), 1)
        self.assertIn("no longer held", self.err)

    def test_release(self):
        self.session()
        a = held.open_ask("alpha", "permission", {})
        self.assertEqual(self.cli("answer", "alpha", "--ask", a, "--release"), 0, self.err)
        self.assertEqual(held.read_answer("alpha", a), {"release": True})
        self.assertEqual(self.cli("answer", "alpha", "--release"), 1)
        self.assertIn("--ask", self.err)
        b = held.open_ask("alpha", "permission", {})
        self.assertEqual(self.cli("answer", "alpha", "--ask", b, "--release", "--", "allow"), 1)
        self.assertIsNone(held.read_answer("alpha", b))

    def test_a_held_ask_is_needed(self):
        self.session()
        self.assertEqual(self.cli("answer", "alpha", "--", "ok"), 1)
        self.assertIn("SendMessage", self.err)
        self.assertEqual(self.cli("answer", "alpha", "--ask", "gone", "--", "ok"), 1)
        self.assertIn("ask gone of alpha is no longer held", self.err)
        self.assertEqual(self.cli("answer", "alpha", "--ask", "gone", "--release"), 1)
        self.assertFalse(os.path.exists(os.path.join(work.session_dir("alpha"), "log.jsonl")))
        a = held.open_ask("alpha", "permission", {})
        self.assertEqual(self.cli("answer", "alpha", "--ask", a), 1)
        self.assertIn("text after --", self.err)

    def test_an_ask_closed_midway_fails(self):
        self.session()
        a = held.open_ask("alpha", "permission", {})
        real = held.answer_ask
        held.answer_ask = lambda *x: False  # the hook closed it between the look and the write
        try:
            self.assertEqual(self.cli("answer", "alpha", "--ask", a, "--", "allow"), 1)
        finally:
            held.answer_ask = real
        self.assertIn("no longer held", self.err)

    def test_answers_are_logged(self):
        self.session()
        a = held.open_ask("alpha", "permission", {})
        self.cli("answer", "alpha", "--ask", a, "--", "allow")
        b = held.open_ask("alpha", "question", {"questions": QUESTIONS[:1]})
        self.cli("answer", "alpha", "--ask", b, "--release")
        first, second = log_lines("alpha")
        self.assertEqual((first["ask"], first["text"], first["release"]), (a, "allow", False))
        self.assertEqual((second["ask"], second["text"], second["release"]), (b, "", True))
        self.assertIsInstance(first["at"], float)

    def test_unknown_session_fails(self):
        self.assertEqual(self.cli("answer", "nobody", "--ask", "x", "--", "x"), 1)
        self.assertIn("unknown session", self.err)

    def test_json_rejects_a_partial_answer(self):
        self.session()
        a = held.open_ask("alpha", "question", {"questions": QUESTIONS})
        self.assertEqual(self.cli("answer", "alpha", "--ask", a, "--json", "--",
                                  json.dumps({u"Welche Farbe für Knöpfe?": "Blue"}, ensure_ascii=False)), 1)
        self.assertIn("Which toppings?", self.err)
        self.assertIn("every question", self.err)
        self.assertIsNone(held.read_answer("alpha", a))

    def test_json_rejects_unknown_questions_and_nulls(self):
        self.session()
        a = held.open_ask("alpha", "question", {"questions": QUESTIONS})
        self.assertEqual(self.cli("answer", "alpha", "--ask", a, "--json", "--", json.dumps({"Nope": "x"})), 1)
        self.assertIn("Which toppings?", self.err)
        for bad in ({u"Welche Farbe für Knöpfe?": None, "Which toppings?": "Ham"}, {u"Welche Farbe für Knöpfe?": "Red", "Which toppings?": ["Ham", None]}):
            self.assertEqual(self.cli("answer", "alpha", "--ask", a, "--json", "--",
                                      json.dumps(bad, ensure_ascii=False)), 1)
            self.assertIn("null", self.err)
        self.assertIsNone(held.read_answer("alpha", a))

    def test_the_hook_takes_the_answer_as_written(self):
        env = self.session()

        def run():
            end = time.time() + 5
            while time.time() < end:
                asks = held.pending_asks("alpha")
                if asks:
                    self.cli("answer", "alpha", "--ask", asks[0]["id"], "--json", "--",
                             json.dumps({u"Welche Farbe für Knöpfe?": "Blue", "Which toppings?": "Cheese, Ham"}, ensure_ascii=False))
                    return
                time.sleep(0.05)
        t = threading.Thread(target=run)
        t.start()
        out = hooks.pre_tool_use(self.ask_input(), env)
        t.join()
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["answers"]["Which toppings?"], "Cheese, Ham")


if __name__ == "__main__":
    unittest.main()
