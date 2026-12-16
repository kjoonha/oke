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

    def test_the_last_message_from_a_peer(self):
        path = self.write("s-1", [
            peer("oke-orchestrator", "Approved.", "2026-12-16T02:01:00.000Z"),
            peer("someone-else", "hi"),
            peer("oke-orchestrator", u"계속해.", "2026-12-16T02:05:00.000Z"),
            assistant("m1", text("ok")),
        ])
        body, at = transcript.last_from(path, "oke-orchestrator")
        self.assertEqual(body, u"계속해.")
        self.assertAlmostEqual(at, 1797386700.0, delta=1)
        self.assertEqual(transcript.last_from(path, "nobody"), (None, None))
        self.assertEqual(transcript.last_from(None, "oke-orchestrator"), (None, None))


if __name__ == "__main__":
    unittest.main()
