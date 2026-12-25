import io
import json
import os
import unittest

import transcript
from worktestutil import WorkBase


def assistant(mid, *blocks, **extra):
    e = {"type": "assistant", "isSidechain": False, "timestamp": "2026-12-16T02:00:00.000Z",
         "message": {"id": mid, "role": "assistant", "content": list(blocks)}}
    e.update(extra)
    return e


def text(t):
    return {"type": "text", "text": t}


def peer(name, body, ts="2026-12-16T02:10:00.000Z"):
    return {"type": "user", "isSidechain": False, "isMeta": True, "timestamp": ts,
            "origin": {"kind": "peer", "name": name, "body": body, "from": "uds:x"},
            "message": {"role": "user", "content": "<cross-session-message>%s</cross-session-message>" % body}}


class TestTranscript(WorkBase):
    def setUp(self):
        super(TestTranscript, self).setUp()
        self.conf = self.path("claude-config")
        os.environ["CLAUDE_CONFIG_DIR"] = self.conf

    def write(self, sid, entries, project="C--w-repo"):
        folder = os.path.join(self.conf, "projects", project)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, sid + ".jsonl")
        with io.open(path, "w", encoding="utf-8") as f:
            for e in entries:
                f.write((e if isinstance(e, str) else json.dumps(e, ensure_ascii=False)) + u"\n")
        return path

    def test_find_by_session_id_in_any_project(self):
        path = self.write("s-1", [], project="C--elsewhere")
        self.assertEqual(os.path.normcase(transcript.find("s-1")), os.path.normcase(path))
        self.assertIsNone(transcript.find("s-2"))
        self.assertIsNone(transcript.find(None))
        self.assertIsNone(transcript.find("../x"))

    def test_last_message_is_the_last_assistant_message_verbatim(self):
        path = self.write("s-1", [
            assistant("m1", text("first")),
            assistant("m2", {"type": "thinking", "thinking": "hm"}),
            assistant("m2", text(u"Design:\n- one\n\nDo you approve this design?")),
            assistant("m2", {"type": "tool_use", "name": "Bash", "input": {}}),
            assistant("m3", text("a subagent"), isSidechain=True),
            "not json",
            peer("oke-orchestrator", "go on"),
        ])
        self.assertEqual(transcript.last_message(path), u"Design:\n- one\n\nDo you approve this design?")

    def test_one_message_split_over_entries_is_joined(self):
        path = self.write("s-1", [assistant("m1", text("part one")), assistant("m1", text("part two"))])
        self.assertEqual(transcript.last_message(path), "part one\n\npart two")

    def test_no_message(self):
        self.assertEqual(transcript.last_message(self.write("s-1", [])), u"")
        self.assertEqual(transcript.last_message(None), u"")
        self.assertEqual(transcript.last_message(self.path("missing.jsonl")), u"")

    def test_stopped_at_is_the_last_assistant_entry(self):
        def at(entry, minute):
            return dict(entry, timestamp="2026-12-16T02:%02d:00.000Z" % minute)

        def user(content):
            return {"type": "user", "isSidechain": False, "message": {"role": "user", "content": content}}

        base = 1797386400.0  # 2026-12-16T02:00:00Z
        said = [at(assistant("m1", text("done?")), 1),
                at(assistant("m1", {"type": "tool_use", "name": "Bash", "input": {}}), 2)]
        later = [at(user([{"type": "tool_result", "content": "ok"}]), 3),
                 at(user("<command-name>/model</command-name>"), 4),
                 at(assistant("m2", text("a subagent"), isSidechain=True), 5)]
        self.assertEqual(transcript.read(self.write("s-1", said + later))["stopped_at"], base + 120)
        stop = at(user([text("[Request interrupted by user]")]), 6)
        self.assertEqual(transcript.read(self.write("s-2", said + [stop]))["stopped_at"], base + 360)
        self.assertIsNone(transcript.read(self.write("s-3", [at(user("hi"), 1)]))["stopped_at"])
        self.assertIsNone(transcript.read(None)["stopped_at"])

    def test_claude_codes_own_no_response_entry_does_not_restart_the_wait(self):
        def synthetic(body, minute):
            e = assistant("m%d" % minute, text(body), timestamp="2026-12-16T02:%02d:00.000Z" % minute)
            e["message"]["model"] = "<synthetic>"
            return e

        base = 1797386400.0  # 2026-12-16T02:00:00Z
        said = [assistant("m1", text("done?"))]
        resumed = said + [synthetic("No response requested.", 7)]
        self.assertEqual(transcript.read(self.write("s-1", resumed))["stopped_at"], base)
        failed = said + [synthetic("API Error: overloaded", 8)]  # a turn that did stop
        self.assertEqual(transcript.read(self.write("s-2", failed))["stopped_at"], base + 480)

    def test_the_last_message_from_a_peer(self):
        path = self.write("s-1", [
            peer("oke-orchestrator", "Approved.", "2026-12-16T02:01:00.000Z"),
            peer("someone-else", "hi"),
            peer("oke-orchestrator", u"Weiter, natürlich.", "2026-12-16T02:05:00.000Z"),
            assistant("m1", text("ok")),
        ])
        got = transcript.read(path, "oke-orchestrator")
        body, at = got["said"], got["said_at"]
        self.assertEqual(body, u"Weiter, natürlich.")
        self.assertAlmostEqual(at, 1797386700.0, delta=1)
        self.assertIsNone(transcript.read(path, "nobody")["said"])
        self.assertIsNone(transcript.read(None, "oke-orchestrator")["said"])

    def test_times_keep_their_fraction(self):
        path = self.write("s-1", [peer("oke-orchestrator", "a", "2026-12-16T02:05:00.250Z")])
        self.assertAlmostEqual(transcript.read(path, "oke-orchestrator")["said_at"] % 1, 0.25, places=3)

    def test_a_long_transcript_is_read_from_its_end(self):
        early = [assistant("m%d" % i, text("x" * 2000)) for i in range(2000)]  # some 4 MB
        path = self.write("s-1", early + [peer("oke-orchestrator", "go"), assistant("last", text("the end"))])
        size = os.path.getsize(path)
        read = [0]
        real = io.open

        class Counting(object):
            def __init__(self, f):
                self.f = f

            def read(self, n=-1):
                data = self.f.read(n)
                read[0] += len(data)
                return data

            def __getattr__(self, k):
                return getattr(self.f, k)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.f.close()
        transcript.io.open = lambda *a, **k: Counting(real(*a, **k))
        self.addCleanup(setattr, transcript.io, "open", real)
        got = transcript.read(path, "oke-orchestrator")
        self.assertEqual((got["message"], got["said"]), ("the end", "go"))
        self.assertLess(read[0], size // 10)

    def test_one_read_gives_the_message_and_what_a_peer_said(self):
        path = self.write("s-1", [peer("oke-orchestrator", "Approved.", "2026-12-16T02:01:00.000Z"),
                                  assistant("m1", text("part one")), assistant("m1", text("part two"))])
        got = transcript.read(path, "oke-orchestrator")
        self.assertEqual(got["message"], "part one\n\npart two")
        self.assertEqual(got["said"], "Approved.")
        self.assertIsNotNone(got["said_at"])
        self.assertEqual(transcript.read(None, "x"),
                         {"message": u"", "said": None, "said_at": None, "stopped_at": None})

def human(content, **extra):
    e = {"type": "user", "isSidechain": False, "origin": {"kind": "human"},
         "message": {"role": "user", "content": content}}
    e.update(extra)
    return e


class TypedMessagesTest(WorkBase):
    def test_only_what_the_person_typed(self):
        path = self.path("t.jsonl")
        entries = [
            human("fix the login bug"),
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}},
            human("Base directory for this skill", isMeta=True),
            human("<command-name>/clear</command-name>\n            <command-message>clear</command-message>\n"
                  "            <command-args></command-args>"),
            human("<command-message>oke:adopt</command-message>\n<command-name>/oke:adopt</command-name>\n"
                  "<command-args>a merge it</command-args>"),
            human("<local-command-stdout>Set model to opus</local-command-stdout>"),
            human("<local-command-caveat>Caveat: the messages below were generated by the user while running "
                  "local commands.</local-command-caveat>"),
            human("<bash-input>ls</bash-input>"),
            human("<bash-stdout>a.txt</bash-stdout><bash-stderr></bash-stderr>"),
            {"type": "user", "origin": {"kind": "peer", "name": "oke-orchestrator"},
             "message": {"role": "user", "content": "approved"}},
            human([{"type": "text", "text": "use bcrypt"}]),
            human("sub", isSidechain=True),
            {"type": "user", "origin": "human", "message": {"role": "user", "content": "odd origin"}},
            {"type": "user", "origin": {"kind": "task-notification"},
             "message": {"role": "user", "content": "<task-notification>done</task-notification>"}},
        ]
        with io.open(path, "w", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(e) + u"\n")
        self.assertEqual(transcript.typed_messages(path), ["fix the login bug", "use bcrypt"])

    def test_print_mode_prompts_have_no_origin(self):
        path = self.path("p.jsonl")

        def bare(content, **extra):
            e = {"type": "user", "isSidechain": False, "message": {"role": "user", "content": content}}
            e.update(extra)
            return e
        entries = [
            bare("Remember this: the login timeout should be 30 minutes."),
            bare("<command-message>oke:adopt</command-message>\n<command-name>/oke:adopt</command-name>"),
            bare("Base directory for this skill: expanded body", isMeta=True),
            bare([{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]),
            bare("This session is being continued from a previous conversation...", isCompactSummary=True),
            bare("shown only in the transcript", isVisibleInTranscriptOnly=True),
            bare([{"type": "text", "text": "[Request interrupted by user for tool use]"}]),
            bare("[Request interrupted by user]"),
            bare("sub", isSidechain=True),
            bare("from a peer", origin={"kind": "peer", "name": "x"}),
            bare("typed too", origin={"kind": "human"}),
        ]
        with io.open(path, "w", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(e) + u"\n")
        self.assertEqual(transcript.typed_messages(path),
                         ["Remember this: the login timeout should be 30 minutes.", "typed too"])

    def test_missing_file(self):
        self.assertEqual(transcript.typed_messages(None), [])
        self.assertEqual(transcript.typed_messages(self.path("nope.jsonl")), [])


if __name__ == "__main__":
    unittest.main()
