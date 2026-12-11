"""The runtime commands the skills call instead of herdr (runtime layer, step 2)."""
import io
import json
import os
import shutil
import stat
import unittest

import team as oke
import runtime_herdr
from test_oke import J, E, OK, SpawnBase  # noqa: F401


class TestRuntimeCommands(SpawnBase):
    def argv(self):
        return [c["argv"] if isinstance(c, dict) else c for c in self.calls()]

    def test_agents_lists_names(self):
        self.fake({"agent list": [J({"agents": [{"name": "pm-a"}, {"name": "j-w1"}, {}]})]})
        self.assertEqual(self.cli("agents"), 0)
        self.assertEqual(json.loads(self.out), ["j-w1", "pm-a"])

    def test_read_keys_attach_close(self):
        self.fake({"agent read": [{"stdout": "screen\n", "exit": 0}], "agent send-keys": [J({})],
                   "agent focus": [J({})], "pane close": [J({})]})
        self.assertEqual(self.cli("read", "pm-a"), 0)
        self.assertEqual(self.out, "screen\n")
        self.assertEqual(self.cli("keys", "pm-a", "down", "enter"), 0)
        self.assertEqual(self.cli("attach", "pm-a"), 0)
        self.assertEqual(self.cli("close", "w1:p4"), 0)
        joined = [" ".join(a) for a in self.argv()]
        self.assertIn("agent send-keys pm-a down enter", joined)
        self.assertIn("agent focus pm-a", joined)
        self.assertIn("pane close w1:p4", joined)

    def test_close_takes_several_panes_and_errors_name_the_runtime(self):
        self.fake({"pane close": [J({})]})
        self.assertEqual(self.cli("close", "w1:p4", "w1:p5"), 0, self.err)
        joined = [" ".join(a) for a in self.argv()]
        self.assertIn("pane close w1:p4", joined)
        self.assertIn("pane close w1:p5", joined)
        self.assertEqual(json.loads(self.out)["closed"], ["w1:p4", "w1:p5"])
        self.fake({"pane close": [E("pane_not_found", "pane w1:p3 not found"), J({})]})
        self.assertEqual(self.cli("close", "w1:p3", "w1:p6"), 1)
        out = json.loads(self.out)
        self.assertEqual(out["closed"], ["w1:p6"])  # the first failing did not stop the second
        self.assertIn("pane_not_found", out["failed"]["w1:p3"])
        self.fake({"pane close": [J({}), E("herdr_unavailable", "down")]})
        self.assertEqual(self.cli("close", "w1:p4", "w1:p5"), 2)
        self.assertEqual(json.loads(self.out)["closed"], ["w1:p4"])  # what closed before the outage
        self.fake({"pane close": [E("pane_not_found", "pane w1:p9 not found")]})
        self.assertEqual(self.cli("close", "w1:p9"), 1)
        self.assertIn("herdr error: pane_not_found", self.err)

    def pathless_job(self):
        """Job fix-a of PM pm-toy, with no path yet: its PM works in its role's folder (never the job's own,
        which `job archive` moves)."""
        self.assertEqual(self.cli("pm", "add", "pm-toy", "--about", "the toy app"), 0, self.err)
        self.assertEqual(self.cli("job", "new", "fix-a", "--pm", "pm-toy"), 0, self.err)
        os.makedirs(oke.pm_job_dir("fix-a"))
        return oke.pm_dir("pm-toy")

    def test_place_splits_next_to_a_pane_in_the_roles_folder(self):
        folder = self.pathless_job()
        self.fake({"pane list": [J({"panes": [{"pane_id": "w1:p1", "cwd": self.repo},
                                              {"pane_id": "w2:p3", "cwd": folder}]})],
                   "pane split": [J({"pane": {"pane_id": "w2:p4"}})]})
        self.assertEqual(self.cli("place", "fix-a"), 0, self.err)
        self.assertEqual(json.loads(self.out), {"place": "w2:p4"})
        self.assertIn("--pane w2:p3", " ".join(self.argv()[-1]))

    def test_place_opens_a_workspace_labelled_with_the_job(self):
        folder = self.pathless_job()
        self.fake({"pane list": [J({"panes": []})],
                   "workspace create": [J({"root_pane": {"pane_id": "w5:p1"}})]})
        self.assertEqual(self.cli("place", "fix-a"), 0, self.err)
        self.assertEqual(json.loads(self.out), {"place": "w5:p1"})
        create = [a for a in self.argv() if a[:2] == ["workspace", "create"]][0]
        self.assertEqual(create[create.index("--label") + 1], "fix-a")
        self.assertEqual(oke.normalize_path(create[create.index("--cwd") + 1]), oke.normalize_path(folder))

    def test_place_refuses_an_unknown_job(self):
        self.fake({})
        self.assertEqual(self.cli("place", "nope"), 1)
        self.assertIn("unknown job nope", self.err)
        self.assertEqual(self.argv(), [])

    TAB = J({"type": "tab_created", "tab": {"tab_id": "w1:t4", "workspace_id": "w1"},
             "root_pane": {"pane_id": "w1:p9", "tab_id": "w1:t4", "workspace_id": "w1"}})
    PM_PANE = J({"pane": {"pane_id": "w1:p3", "workspace_id": "w1", "terminal_id": "term-3"}})

    def pm_pane(self, pane):
        state = oke.load_state()
        state["pms"][self.pm]["pm"]["pane"] = pane
        oke.save_state(state)

    def in_worktree(self, job):
        state = oke.load_state()
        state["jobs"][job]["worktree"] = {"path": self.wt_path(job)}
        oke.save_state(state)

    def wt_path(self, job):
        return runtime_herdr.worktree_folder(self.repo, "oke/" + job)

    def panes(self, *tabs):
        """`pane list` with the PM's own tab w1:t1, and a pane in each (tab, cwd) given."""
        out = [{"pane_id": "w1:p3", "tab_id": "w1:t1", "workspace_id": "w1", "cwd": oke.pm_dir(self.pm)}]
        for n, (tab, cwd) in enumerate(tabs):
            out.append({"pane_id": "%s:p%d" % (tab.split(":")[0], 20 + n), "tab_id": tab,
                        "workspace_id": tab.split(":")[0], "cwd": cwd})
        return J({"panes": out})

    def closes(self):
        return [a for a in self.argv() if a[1:2] == ["close"]]

    def root_ws(self, ws="w3"):
        """`workspace list` with the repository's own checkout open as workspace `ws`."""
        return J({"workspaces": [{"workspace_id": ws, "worktree": {"checkout_path": self.repo}}]})

    def opened(self, job, ws="w1", tab=None):
        """A scenario where job's worktree is already open as workspace `ws`: OKe adds a tab there."""
        return {"workspace list": [J({"workspaces": [
                    {"workspace_id": "w3", "worktree": {"checkout_path": self.repo}},
                    {"workspace_id": ws, "worktree": {"checkout_path": self.wt_path(job).replace("\\", "/")}}]})],
                "tab create": [tab or self.TAB]}

    WT_OPENED = J({"already_open": False, "workspace": {"workspace_id": "w7"},
                   "root_pane": {"pane_id": "w7:p1", "tab_id": "w7:t1", "workspace_id": "w7"}})

    def test_worktree_opens_under_the_repositorys_workspace_and_remove_closes_it(self):
        self.fake({"workspace list": [self.root_ws()], "worktree list": [J({"worktrees": []})],
                   "worktree open": [self.WT_OPENED]})
        self.assertEqual(self.cli("worktree", "fix-a"), 1)  # no such job
        self.job("fix-a", "working")
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        wt = self.wt_path("fix-a")
        self.assertEqual(json.loads(self.out), {"id": "w7", "path": wt, "place": "w7:p1"})
        self.assertEqual(oke.git_out(wt, "rev-parse", "--abbrev-ref", "HEAD")[1].strip(), "oke/fix-a")
        opened = self.argv_of("worktree", "open")[-1]
        self.assertEqual(opened[opened.index("--workspace") + 1], "w3")  # under the repository's
        self.assertEqual(opened[opened.index("--path") + 1], wt)
        self.assertEqual(opened[opened.index("--label") + 1], "fix-a")
        self.assertIn("--no-focus", opened)
        self.assertFalse(self.argv_of("workspace", "create"))
        self.assertFalse(self.argv_of("tab", "create"))
        # herdr named the workspace and numbered its tab (seen live: `1`): the tab gets the job's name too
        self.assertEqual(self.argv_of("tab", "rename"), [["tab", "rename", "w7:t1", "fix-a"]])
        rec = oke.load_state()["jobs"]["fix-a"]["worktree"]
        self.assertEqual(rec.pop("start"), oke.git_out(wt, "rev-parse", "HEAD")[1])  # its reviews diff from it
        here = oke.git_out(oke.load_state()["jobs"]["fix-a"]["path"], "symbolic-ref", "--short", "HEAD")[1].strip()
        self.assertEqual(rec.pop("base_branch"), here)  # its change goes back there
        self.assertEqual(rec, {"id": "w7", "path": wt, "tabs": ["w7"], "place": "w7:p1"})
        # its workspace is closed with it, then the checkout goes; the branch stays
        self.fake({"pane list": [self.panes(("w7:t1", wt), ("w7:t2", wt))], "workspace close": [J({"type": "ok"})]})
        removed_after_close = []
        remove = oke.runtime_bg.git_worktree_remove
        oke.runtime_bg.git_worktree_remove = lambda *a, **k: removed_after_close.append(
            ["workspace", "close", "w7"] in self.argv()) or remove(*a, **k)
        self.addCleanup(setattr, oke.runtime_bg, "git_worktree_remove", remove)
        self.assertEqual(self.cli("worktree", "--remove", "w7", "--job", "fix-a"), 0, self.err)
        self.assertEqual(self.closes(), [["workspace", "close", "w7"]])
        self.assertEqual(removed_after_close, [True])  # the workspace first: its shell sits in the folder
        self.assertFalse(os.path.exists(wt))
        self.assertEqual(oke.git_out(self.repo, "rev-parse", "-q", "--verify", "oke/fix-a")[0], 0)

    def test_the_shell_of_a_repository_workspace_opened_for_a_job_closes_with_it(self):
        # seen live: the repository's workspace, opened for a job's worktree, kept its first shell after the job
        self.job("fix-a", "working")
        wt = self.wt_path("fix-a")
        self.fake({"workspace list": [J({"workspaces": []})], "pane list": [J({"panes": []})],
                   "workspace create": [J({"workspace": {"workspace_id": "w8"}, "root_pane": {"pane_id": "w8:p1"}})],
                   "worktree list": [J({"worktrees": []})], "worktree open": [self.WT_OPENED]})
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["worktree"]["spare"], "w8:p1")
        shell = J({"pane": {"pane_id": "w8:p1", "workspace_id": "w8", "cwd": self.repo}})
        self.fake({"pane list": [self.panes(("w7:t1", wt))], "workspace close": [J({"type": "ok"})], "pane get": [shell],
                   "agent list": [J({"agents": []})], "pane close": [J({"type": "ok"})]})
        self.assertEqual(self.cli("worktree", "--remove", "w7", "--job", "fix-a"), 0, self.err)
        self.assertEqual(self.closes(), [["workspace", "close", "w7"], ["pane", "close", "w8:p1"]])
        # a shell the user took over stays: an agent runs in it, or it moved to another folder
        rt = runtime_herdr.HerdrRuntime()
        self.fake({"pane get": [shell], "agent list": [J({"agents": [{"pane_id": "w8:p1", "name": "mine"}]})]})
        self.assertFalse(rt.close_spare("w8:p1", self.repo))
        moved = J({"pane": {"pane_id": "w8:p1", "cwd": os.path.join(self.repo, "pkg")}})
        self.fake({"pane get": [moved], "agent list": [J({"agents": []})]})
        self.assertFalse(rt.close_spare("w8:p1", self.repo))
        self.assertFalse(self.closes())

    def test_the_repositorys_workspace_is_found_by_a_pane_else_opened_first(self):
        self.job("fix-a", "working")
        wt = self.wt_path("fix-a")
        pm = {"pane_id": "w1:p3", "tab_id": "w1:t1", "workspace_id": "w1", "cwd": oke.pm_dir(self.pm)}
        below = {"pane_id": "w6:p1", "tab_id": "w6:t1", "workspace_id": "w6", "cwd": os.path.join(self.repo, "pkg")}
        inrepo = {"pane_id": "w3:p1", "tab_id": "w3:t1", "workspace_id": "w3", "cwd": self.repo + os.sep}
        # herdr does not know the checkout yet: a pane in the folder itself (not a subfolder) names it
        self.fake({"workspace list": [J({"workspaces": [{"workspace_id": "w1"}]})],
                   "pane list": [J({"panes": [pm, below, inrepo]})],
                   "worktree list": [J({"worktrees": []})], "worktree open": [self.WT_OPENED]})
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        opened = self.argv_of("worktree", "open")[-1]
        self.assertEqual(opened[opened.index("--workspace") + 1], "w3")
        self.assertFalse(self.argv_of("workspace", "create"))
        # no workspace in the repository (only the PM's and a subfolder's): the repository's is opened first,
        # named after its folder, and the worktree under it
        self.fake({"workspace list": [J({"workspaces": []})], "pane list": [J({"panes": [pm, below]})],
                   "workspace create": [J({"workspace": {"workspace_id": "w8"}, "root_pane": {"pane_id": "w8:p1"}})],
                   "worktree list": [J({"worktrees": []})], "worktree open": [self.WT_OPENED]})
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        made = self.argv_of("workspace", "create")[0]
        self.assertEqual(made[made.index("--cwd") + 1], self.repo)
        self.assertEqual(made[made.index("--label") + 1], "toy")
        opened = self.argv_of("worktree", "open")[-1]
        self.assertEqual(opened[opened.index("--workspace") + 1], "w8")
        self.assertEqual(opened[opened.index("--path") + 1], wt)
        self.assertEqual(json.loads(self.out)["id"], "w7")  # the worktree's workspace, never the repository's

    def test_an_open_worktree_workspace_gets_a_tab_and_keeps_its_name(self):
        self.job("fix-a", "working")
        wt = self.wt_path("fix-a")
        self.fake(self.opened("fix-a", ws="w5", tab=J({"tab": {"tab_id": "w5:t2"}, "root_pane": {"pane_id": "w5:p4"}})))
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        self.assertEqual(json.loads(self.out), {"id": "w5:t2", "path": wt, "place": "w5:p4"})
        made = self.argv_of("tab", "create")[0]
        self.assertEqual(made[made.index("--workspace") + 1], "w5")
        self.assertEqual(made[made.index("--label") + 1], "fix-a")
        self.assertFalse(self.argv_of("worktree", "open"))  # open would rename the user's workspace
        # open under another root (herdr lists it in the repository's group only): found by the list
        self.fake({"workspace list": [self.root_ws()], "worktree open": [OK],
                   "worktree list": [J({"worktrees": [{"path": wt.replace("\\", "/"), "open_workspace_id": "w5"}]})],
                   "tab create": [J({"tab": {"tab_id": "w5:t2"}, "root_pane": {"pane_id": "w5:p4"}})]})
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        self.assertEqual(json.loads(self.out)["id"], "w5:t2")
        self.assertEqual(self.argv_of("worktree", "open"), [["worktree", "open", "--help"]])
        # herdr opened it between the list and the open: a tab there too
        self.fake({"workspace list": [self.root_ws()], "worktree list": [J({"worktrees": []})],
                   "worktree open --help": [OK],
                   "worktree open": [J({"already_open": True, "workspace": {"workspace_id": "w5"},
                                        "root_pane": {"pane_id": "w5:p1"}})],
                   "tab create": [J({"tab": {"tab_id": "w5:t3"}, "root_pane": {"pane_id": "w5:p6"}})]})
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        self.assertEqual(json.loads(self.out)["id"], "w5:t3")
        # an older herdr client (no worktree commands: plain text, exit 2): a tab in the repository's workspace
        self.fake({"workspace list": [self.root_ws()],
                   "worktree": [{"stderr": "unknown command: worktree\n", "exit": 2}],
                   "tab create": [J({"tab": {"tab_id": "w3:t2"}, "root_pane": {"pane_id": "w3:p2"}})]})
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        made = self.argv_of("tab", "create")[0]
        self.assertEqual(made[made.index("--workspace") + 1], "w3")
        self.assertEqual(json.loads(self.out)["id"], "w3:t2")
        self.assertFalse(self.argv_of("worktree", "list"))
        # herdr refuses to open it there (a JSON error): a tab in the repository's workspace too
        self.fake({"workspace list": [self.root_ws()], "worktree list": [J({"worktrees": []})],
                   "worktree open --help": [OK], "worktree open": [E("worktree_not_found")],
                   "tab create": [J({"tab": {"tab_id": "w3:t2"}, "root_pane": {"pane_id": "w3:p2"}})]})
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        self.assertEqual(json.loads(self.out)["id"], "w3:t2")
        # a reply without its workspace: an error, never a traceback
        self.fake({"workspace list": [self.root_ws()], "worktree list": [J({"worktrees": []})],
                   "worktree open": [J({"already_open": False})]})
        self.assertEqual(self.cli("worktree", "fix-a"), 1, self.err)
        self.assertIn("left out workspace", self.err)

    def test_a_job_in_a_linked_worktree_opens_under_the_main_checkouts_workspace(self):
        user_wt = self.path("user-wt")
        self.git(self.repo, "worktree", "add", "-q", user_wt, "-b", "feature")
        self.job("fix-a", "working")
        state = oke.load_state()
        state["jobs"]["fix-a"]["path"] = user_wt
        oke.save_state(state)
        self.fake({"workspace list": [J({"workspaces": [
                       {"workspace_id": "w3", "worktree": {"checkout_path": self.repo}},
                       {"workspace_id": "w4", "worktree": {"checkout_path": user_wt}}]})],
                   "worktree list": [J({"worktrees": []})], "worktree open": [self.WT_OPENED]})
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        opened = self.argv_of("worktree", "open")[-1]
        self.assertEqual(opened[opened.index("--workspace") + 1], "w3")  # never the user's w4

    def test_a_workspace_herdr_lost_is_never_oke_s_again(self):
        self.job("fix-a", "working")
        state = oke.load_state()
        state["jobs"]["fix-a"]["worktree"] = {"id": "w7", "path": self.wt_path("fix-a"), "tabs": ["w7"]}
        oke.save_state(state)
        rt = runtime_herdr.HerdrRuntime()
        self.fake({"pane list": [self.panes(("w7:t1", self.wt_path("fix-a")))]})
        oke.forget_gone_tabs(rt)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["worktree"]["id"], "w7")
        self.fake({"pane list": [self.panes()]})  # herdr restarted
        oke.forget_gone_tabs(rt)
        wt = oke.load_state()["jobs"]["fix-a"]["worktree"]
        self.assertEqual((wt["id"], wt["tabs"]), (None, []))
        self.assertEqual(oke.own_places(oke.load_state()["jobs"]["fix-a"]), [])

    def test_the_orchestrators_tab_is_named_oke(self):
        rt = runtime_herdr.HerdrRuntime()
        self.fake({"pane get": [J({"pane": {"pane_id": "w1:p1", "tab_id": "w1:t1"}})], "tab rename": [J({"type": "tab_renamed"})]})
        rt.name_tab("w1:p1", oke.ORCH_TAB)
        self.assertEqual(self.argv_of("tab", "rename"), [["tab", "rename", "w1:t1", "oke"]])

    def test_a_worker_in_place_opens_under_its_repositorys_workspace(self):
        rt = runtime_herdr.HerdrRuntime()
        # the repository's own checkout: a tab in its workspace
        self.fake({"workspace list": [self.root_ws()], "pane list": [J({"panes": []})],
                   "tab create": [J({"tab": {"tab_id": "w3:t2"}, "root_pane": {"pane_id": "w3:p2"}})]})
        self.assertEqual(rt.new_tab(self.repo, "fix-a"), "w3:p2")
        made = self.argv_of("tab", "create")[0]
        self.assertEqual(made[made.index("--workspace") + 1], "w3")
        # none yet: its workspace opens, and the shell herdr starts it with is the place, its tab named for the
        # job (a second tab left that shell behind, empty, after the job: seen live)
        self.fake({"workspace list": [J({"workspaces": []})], "pane list": [J({"panes": []})],
                   "workspace create": [J({"workspace": {"workspace_id": "w8"}, "root_pane": {"pane_id": "w8:p1"}})],
                   "pane get": [J({"pane": {"pane_id": "w8:p1", "tab_id": "w8:t1"}})], "tab rename": [OK]})
        self.assertEqual(rt.new_tab(self.repo, "fix-a"), "w8:p1")
        self.assertFalse(self.argv_of("tab", "create"))
        self.assertEqual(self.argv_of("tab", "rename"), [["tab", "rename", "w8:t1", "fix-a"]])
        # a linked worktree of it (the user's): its own worktree workspace under the repository's
        wt = self.path("user-wt")
        self.git(self.repo, "worktree", "add", "-q", wt, "-b", "feature")
        self.fake({"workspace list": [self.root_ws()], "pane list": [J({"panes": []})],
                   "worktree list": [J({"worktrees": []})], "worktree open": [self.WT_OPENED]})
        self.assertEqual(rt.new_tab(wt, "fix-a"), "w7:p1")
        opened = self.argv_of("worktree", "open")[-1]
        self.assertEqual(opened[opened.index("--workspace") + 1], "w3")
        # a subfolder of it: one tab there, in the repository's workspace (no stray worktree workspace)
        os.makedirs(os.path.join(wt, "pkg"))
        self.fake({"workspace list": [self.root_ws()], "pane list": [J({"panes": []})],
                   "tab create": [J({"tab": {"tab_id": "w3:t5"}, "root_pane": {"pane_id": "w3:p5"}})]})
        self.assertEqual(rt.new_tab(os.path.join(wt, "pkg"), "fix-a"), "w3:p5")
        self.assertFalse(self.argv_of("worktree", "open"))
        # not in git: a workspace of its own
        self.fake({"pane list": [J({"panes": []})],
                   "workspace create": [J({"workspace": {"workspace_id": "w9"}, "root_pane": {"pane_id": "w9:p1"}})]})
        self.assertEqual(rt.new_tab(self.path("nogit"), "x"), "w9:p1")
        self.assertFalse(self.argv_of("workspace", "list"))

    def test_worktree_reuses_the_checkout_already_there(self):
        self.job("fix-a", "working")
        self.pm_pane("w1:p3")
        second = J({"type": "tab_created", "tab": {"tab_id": "w1:t5", "workspace_id": "w1"},
                    "root_pane": {"pane_id": "w1:p10", "tab_id": "w1:t5", "workspace_id": "w1"}})
        scenario = self.opened("fix-a")
        scenario["tab create"] = [self.TAB, second]
        self.fake(scenario)
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        self.write(os.path.relpath(os.path.join(self.wt_path("fix-a"), "work.txt"), self.tmp), "kept")
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)  # a second tab, the same folder
        self.assertEqual(json.loads(self.out)["path"], self.wt_path("fix-a"))
        self.assertTrue(os.path.exists(os.path.join(self.wt_path("fix-a"), "work.txt")))
        self.assertEqual(len(self.argv_of("tab", "create")), 2)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["worktree"]["tabs"], ["w1:t4", "w1:t5"])
        # --remove closes both tabs OKe opened there: on Windows a shell in either would keep the
        # folder. The user's own tab there (w1:t2) stays
        os.remove(os.path.join(self.wt_path("fix-a"), "work.txt"))
        wt = self.wt_path("fix-a")
        self.fake({"pane list": [self.panes(("w1:t2", wt), ("w1:t4", wt), ("w1:t5", wt))],
                   "tab close": [J({"type": "ok"})]})
        self.assertEqual(self.cli("worktree", "--remove", "w1:t5", "--job", "fix-a"), 0, self.err)
        self.assertEqual(self.closes(), [["tab", "close", "w1:t4"], ["tab", "close", "w1:t5"]])
        self.assertFalse(os.path.exists(self.wt_path("fix-a")))

    def test_a_folder_in_the_way_fails_and_leaves_no_branch(self):
        self.job("fix-b", "working")
        wt = self.wt_path("fix-b")
        os.makedirs(os.path.dirname(wt))
        runtime_herdr.mark_group(os.path.dirname(wt), self.repo)  # the repository's own folder
        self.write(os.path.relpath(os.path.join(wt, "x.txt"), self.tmp), "x")  # not a worktree
        self.fake({"workspace create": [J({})]})
        self.assertEqual(self.cli("worktree", "fix-b"), 1)
        self.assertIn("worktree_failed", self.err)
        self.assertIn("oke-fix-b", self.err)
        self.assertNotEqual(oke.git_out(self.repo, "rev-parse", "-q", "--verify", "refs/heads/oke/fix-b")[0], 0)
        self.assertEqual(self.argv(), [])
        # git itself fails after making the branch (here a file where its folder goes): the
        # branch goes again, so a retry starts it where it should
        shutil.rmtree(os.path.dirname(self.wt_path("fix-b")))
        self.write(os.path.relpath(os.path.dirname(self.wt_path("fix-b")), self.tmp), "a file")
        self.assertEqual(self.cli("worktree", "fix-b"), 1)
        self.assertIn("worktree_failed", self.err)
        self.assertNotEqual(oke.git_out(self.repo, "rev-parse", "-q", "--verify", "refs/heads/oke/fix-b")[0], 0)

    def test_a_worktree_an_older_oke_made_elsewhere_is_reused(self):
        self.job("fix-a", "working")
        old = os.path.join(runtime_herdr.WORKTREES_ROOT, "toy-1a2b3c4d", "oke-fix-a")  # as an older OKe named it
        self.git(self.repo, "worktree", "add", "-q", old, "-b", "oke/fix-a")
        self.fake({"workspace list": [self.root_ws()], "worktree list": [J({"worktrees": []})],
                   "worktree open": [self.WT_OPENED]})
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        self.assertEqual(oke.normalize_path(json.loads(self.out)["path"]), oke.normalize_path(old))
        self.assertFalse(os.path.exists(self.wt_path("fix-a")))
        self.git(self.repo, "checkout", "-q", "-b", "oke/fix-b")  # the main checkout never counts
        self.assertIsNone(runtime_herdr.checkout_of(self.repo, "oke/fix-b"))

    def test_a_job_in_a_subfolder_gets_the_folder_of_its_repository(self):
        sub = os.path.join(self.repo, "pkg")
        os.makedirs(sub)
        self.assertEqual(oke.normalize_path(runtime_herdr.toplevel(sub)), oke.normalize_path(self.repo))
        self.assertEqual(runtime_herdr.toplevel(self.path("nogit")), self.path("nogit"))

    def test_worktree_folders_are_named_per_repository(self):
        root = runtime_herdr.worktree_folder(os.path.abspath(os.sep), "oke/x")  # a drive root has no name
        self.assertEqual(os.path.dirname(os.path.dirname(root)), runtime_herdr.WORKTREES_ROOT)
        self.assertEqual(os.path.basename(os.path.dirname(root)), "root")
        self.assertEqual(os.path.basename(root), "oke-x")
        self.assertEqual(runtime_herdr.worktree_folder(self.repo + os.sep, "oke/x"), self.wt_path("x"))
        self.assertEqual(os.path.basename(os.path.dirname(self.wt_path("x"))), "toy")  # the repository's name
        # once toy's folder is taken, another repository named toy gets its parent's name before its own
        group = os.path.dirname(self.wt_path("x"))
        os.makedirs(group)
        runtime_herdr.mark_group(group, self.repo)
        twin = self.git_repo(os.path.join("elsewhere", "toy"))
        self.assertEqual(os.path.basename(os.path.dirname(runtime_herdr.worktree_folder(twin, "oke/x"))), "elsewhere_toy")
        self.assertEqual(self.wt_path("x"), os.path.join(group, "oke-x"))  # toy keeps its own
        # a folder from before the mark: a checkout in it names its repository
        os.remove(os.path.join(group, runtime_herdr.GROUP_MARK))
        self.git(self.repo, "worktree", "add", "-q", os.path.join(group, "oke-y"), "-b", "oke/y")
        self.assertEqual(os.path.basename(os.path.dirname(runtime_herdr.worktree_folder(twin, "oke/x"))), "elsewhere_toy")
        self.assertEqual(self.wt_path("x"), os.path.join(group, "oke-x"))

    def test_a_new_worktree_marks_its_repositorys_folder(self):
        self.job("fix-a", "working")
        self.fake({"workspace list": [self.root_ws()], "worktree list": [J({"worktrees": []})],
                   "worktree open": [self.WT_OPENED]})
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        group = os.path.dirname(self.wt_path("fix-a"))
        self.assertEqual(os.path.basename(group), "toy")
        self.assertEqual(runtime_herdr.group_owner(group), runtime_herdr.norm_path(self.repo))

    def test_worktree_places_never_names_a_tab_with_a_pane_elsewhere(self):
        self.job("fix-a", "working")
        wt = self.wt_path("fix-a")
        pm = {"pane_id": "w1:p1", "tab_id": "w1:t1", "workspace_id": "w1", "cwd": oke.pm_dir(self.pm)}
        reviewer = {"pane_id": "w1:p2", "tab_id": "w1:t1", "workspace_id": "w1", "cwd": wt}  # split next to the PM
        worker = {"pane_id": "w1:p5", "tab_id": "w1:t2", "workspace_id": "w1", "cwd": "\\\\?\\" + wt + "\\"}
        shell = {"pane_id": "w1:p6", "tab_id": "w1:t2", "workspace_id": "w1", "cwd": os.path.join(wt, "src")}
        other = {"pane_id": "w1:p7", "tab_id": "w1:t3", "workspace_id": "w1", "cwd": wt + "-old"}
        rt = runtime_herdr.HerdrRuntime()
        self.fake({"pane list": [J({"panes": [pm, reviewer, worker, shell, other]})]})
        every = ["w1:t1", "w1:t2", "w1:t3"]  # as if OKe had opened them all (herdr reuses ids)
        self.assertEqual(rt.worktree_places(self.repo, wt, own=every), ["w1:t2"])
        self.assertEqual(rt.worktree_places(self.repo, wt), [])  # a tab OKe did not open: the user's
        self.fake({"pane list": [J({"panes": [pm, reviewer, other]})]})
        self.assertEqual(rt.worktree_places(self.repo, wt, own=every), [])  # the PM's tab is never closed
        alone = dict(worker, tab_id="w5:t1", workspace_id="w5")
        self.fake({"pane list": [J({"panes": [pm, alone]})]})
        self.assertEqual(rt.worktree_places(self.repo, wt, own=["w5"]), ["w5"])  # the workspace OKe made
        self.assertEqual(rt.worktree_places(self.repo, wt, own=["w5:t1"]), ["w5:t1"])  # a tab OKe made there
        self.assertEqual(rt.worktree_places(self.repo, wt), [])  # one the user opened: nothing

    def git_half_delete(self, wt, keep_git_file):
        """What git's `worktree remove` leaves when Windows locks a file: its record of the
        worktree and the files it could delete are gone, the locked file stays."""
        with io.open(os.path.join(wt, ".git"), encoding="utf-8") as f:
            admin = f.read().split("gitdir:", 1)[1].strip()
        shutil.rmtree(admin)
        for name in os.listdir(wt):
            if name not in ("locked.txt",) + ((".git",) if keep_git_file else ()):
                p = os.path.join(wt, name)
                shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        raise oke.HerdrError("worktree_failed", "error: failed to delete '%s': Permission denied" % wt)

    def test_remove_waits_for_the_closed_tab_and_finishes_a_half_deleted_folder(self):
        self.job("fix-a", "working")
        self.pm_pane("w1:p3")
        self.fake(self.opened("fix-a"))
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        wt = self.wt_path("fix-a")
        self.write(os.path.relpath(os.path.join(wt, "locked.txt"), self.tmp), "x")
        runtime_herdr.CLOSE_WAIT = 30
        # a reviewer split next to the PM sits in the worktree: never closed, never waited for
        split = {"pane_id": "w1:p7", "tab_id": "w1:t1", "workspace_id": "w1", "cwd": wt}

        def listing(*tabs):
            out = json.loads(self.panes(*tabs)["stdout"])
            out["result"]["panes"].append(split)
            return {"stdout": json.dumps(out), "exit": 0}
        # herdr still lists the closed tab's pane right after the close, then no more
        self.fake({"pane list": [listing(("w1:t4", wt)), listing(("w1:t4", wt)), listing()],
                   "tab close": [J({"type": "ok"})]})
        remove = oke.runtime_bg.git_worktree_remove
        tries = []

        def locked_once(*a, **k):
            tries.append(len(self.argv_of("pane", "list")))
            if len(tries) == 1:
                self.git_half_delete(wt, keep_git_file=True)
            return remove(*a, **k)  # git: "is not a working tree" from now on
        oke.runtime_bg.git_worktree_remove = locked_once
        self.addCleanup(setattr, oke.runtime_bg, "git_worktree_remove", remove)
        self.assertEqual(self.cli("worktree", "--remove", "w1:t4", "--job", "fix-a"), 0, self.err)
        self.assertEqual(tries, [3, 3])  # after the closed tab's pane left (the lookup, then two waits)
        self.assertFalse(os.path.exists(wt))  # the rest deleted directly
        self.assertNotIn("oke-fix-a", oke.git_out(self.repo, "worktree", "list")[1])
        # the checkout's .git file went too: git is not asked again
        wt2 = self.wt_path("fix-c")
        runtime_herdr.git_worktree_add(self.repo, wt2, "oke/fix-c")
        self.write(os.path.relpath(os.path.join(wt2, "locked.txt"), self.tmp), "x")
        tries[:] = []
        oke.runtime_bg.git_worktree_remove = lambda *a, **k: tries.append(1) or self.git_half_delete(wt2, False)
        runtime_herdr.remove_checkout(wt2, self.repo, False)
        self.assertEqual(tries, [1])
        self.assertFalse(os.path.exists(wt2))
        # a folder OKe did not make, outside its worktree folders: never deleted by hand
        # a folder with no .git where OKe makes worktrees: deleted only on --force (read-only files too)
        odd = self.wt_path("fix-d")
        self.write(os.path.relpath(os.path.join(odd, "ro.txt"), self.tmp), "x")
        os.chmod(os.path.join(odd, "ro.txt"), stat.S_IREAD)
        with self.assertRaises(oke.HerdrError):
            runtime_herdr.remove_checkout(odd, self.repo, False)
        self.assertTrue(os.path.isdir(odd))
        runtime_herdr.remove_checkout(odd, self.repo, True)
        self.assertFalse(os.path.exists(odd))
        plain = os.path.dirname(self.write("plain/a.txt", "a"))
        with self.assertRaises(oke.HerdrError):
            runtime_herdr.remove_checkout(plain, self.repo, False)
        self.assertTrue(os.path.exists(os.path.join(plain, "a.txt")))
        # another refusal (changes in it) is not retried
        oke.runtime_bg.git_worktree_remove = lambda *a, **k: tries.append(0) or (_ for _ in ()).throw(
            oke.HerdrError("worktree_failed", "contains modified or untracked files, use --force"))
        tries[:] = []
        with self.assertRaises(oke.HerdrError):
            runtime_herdr.remove_checkout(self.repo, self.repo, False)
        self.assertEqual(tries, [0])

    def test_an_id_no_job_names_is_closed_only_in_that_jobs_worktree(self):
        # after a herdr restart fix-b ran `worktree fix-b` twice: its first tab got w1:t4, fix-a's
        # old id (so fix-a's record lost it), and fix-b names its second tab, w1:t5
        self.job("fix-a", "working")
        self.in_worktree("fix-a")  # so fix-b may start too: two jobs in one checkout take turns
        self.job("fix-b", "working")
        wt_b = self.wt_path("fix-b")
        state = oke.load_state()
        state["jobs"]["fix-a"].update(phase="done", worktree={"id": None, "path": self.path("wt-a")})
        state["jobs"]["fix-b"]["worktree"] = {"id": "w1:t5", "path": wt_b, "tabs": ["w1:t4", "w1:t5"]}
        oke.save_state(state)
        self.fake({"pane list": [self.panes(("w1:t4", wt_b), ("w1:t5", wt_b))], "tab close": [J({})]})
        os.makedirs(self.path("wt-a"))  # fix-a's checkout is still there
        self.assertEqual(self.cli("worktree", "--remove", "w1:t4", "--job", "fix-a"), 1)
        self.assertIn("nothing closed", self.err)
        self.assertEqual(self.closes(), [])  # fix-b's working tab stays
        # fix-a's checkout is gone too: nothing of fix-a's is left, so that is success
        os.rmdir(self.path("wt-a"))
        self.assertEqual(self.cli("worktree", "--remove", "w1:t4", "--job", "fix-a"), 0, self.err)
        self.assertEqual(json.loads(self.out), {"removed": "w1:t4", "already": True})
        self.assertEqual(self.closes(), [])
        self.assertEqual(self.cli("worktree", "--remove", "w1:t4"), 1)  # fix-b still works
        self.assertEqual(self.closes(), [])
        state = oke.load_state()
        state["jobs"]["fix-b"]["phase"] = "done"
        oke.save_state(state)
        self.assertEqual(self.cli("worktree", "--remove", "w1:t4"), 0, self.err)  # a finished job's tab
        self.assertEqual(self.closes(), [["tab", "close", "w1:t4"]])

    def test_worktree_remove_after_its_tab_closed(self):
        # the user closed the worktree's tab: herdr has nothing left there to close
        self.job("fix-a", "reviewing")
        self.pm_pane("w1:p3")
        self.fake(self.opened("fix-a"))
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        wt = self.wt_path("fix-a")
        self.fake({"pane list": [self.panes()]})
        self.assertEqual(self.cli("worktree", "--remove", "w1:t4", "--job", "fix-a"), 0, self.err)
        self.assertEqual(self.argv_of("tab", "close"), [])  # nothing open there: nothing closed
        self.assertFalse(os.path.exists(wt))
        self.assertEqual(oke.git_out(self.repo, "rev-parse", "-q", "--verify", "oke/fix-a")[0], 0)  # the branch stays
        self.fake({"pane list": [self.panes()], "workspace close": [J({})]})
        self.assertEqual(self.cli("worktree", "--remove", "w8"), 1)  # no job's: nothing closed
        self.assertIn("nothing closed", self.err)
        self.assertEqual(self.closes(), [])

    def test_worktree_remove_of_a_folder_already_deleted(self):
        # the user deleted it, or a Windows delete stopped half way: git's list is pruned
        self.job("fix-a", "reviewing")
        wt = self.path("wt-fix-a")
        self.git(self.repo, "worktree", "add", "-q", wt, "-b", "oke/fix-a")
        state = oke.load_state()
        state["jobs"]["fix-a"]["worktree"] = {"id": "w1:t7", "path": wt}
        oke.save_state(state)
        shutil.rmtree(wt)
        self.fake({"pane list": [self.panes()]})
        self.assertEqual(self.cli("worktree", "--remove", "w1:t7", "--job", "fix-a"), 0, self.err)
        self.assertNotIn("wt-fix-a", oke.git_out(self.repo, "worktree", "list")[1])

    def test_a_workspace_id_another_job_works_in_is_never_removed(self):
        # herdr reused w1:t7 for fix-b after a restart; fix-a's PM still names it
        self.job("fix-b", "working")
        state = oke.load_state()
        state["jobs"]["fix-b"]["worktree"] = {"id": "w1:t7", "path": self.path("wt-fix-b")}
        oke.save_state(state)
        self.fake({"tab close": [J({})]})
        self.assertEqual(self.cli("worktree", "--remove", "w1:t7"), 1)
        self.assertIn("fix-b", self.err)
        self.assertEqual(self.argv(), [])  # herdr was never asked

    def test_with_job_a_workspace_id_of_another_open_job_is_never_removed(self):
        self.job("fix-b", "reviewing")  # approved while the PM still finishes fix-a
        state = oke.load_state()
        state["jobs"]["fix-b"]["worktree"] = {"id": "w1:t3", "path": self.path("wt-fix-b"), "tabs": ["w1:t3"]}
        oke.save_state(state)
        self.fake({"tab close": [J({})], "pane list": [self.panes(("w1:t3", self.path("wt-fix-b")))]})
        self.assertEqual(self.cli("worktree", "--remove", "w1:t3", "--job", "fix-a"), 1)
        self.assertIn("fix-b", self.err)
        self.assertEqual(self.argv(), [])  # herdr was never asked
        self.assertEqual(self.cli("worktree", "--remove", "w1:t3", "--job", "fix-b"), 0, self.err)
        self.assertEqual(self.closes(), [["tab", "close", "w1:t3"]])

    def test_a_reused_id_never_closes_what_is_not_the_jobs_now(self):
        # herdr reuses ids after a restart
        self.job("fix-a", "working")
        self.in_worktree("fix-a")  # so fix-b may start too: two jobs in one checkout take turns
        self.job("fix-b", "working")
        self.pm_pane("w1:p3")
        state = oke.load_state()
        state["jobs"]["fix-a"]["worktree"] = {"id": "w1:t4", "path": self.path("wt-old")}
        oke.save_state(state)
        self.fake(self.opened("fix-b"))
        self.assertEqual(self.cli("worktree", "fix-b"), 0, self.err)
        self.assertIsNone(oke.load_state()["jobs"]["fix-a"]["worktree"]["id"])  # the stale id is dropped, not the folder
        wt = self.wt_path("fix-b")
        # two jobs naming one id (an older state): only a tab open in a job's worktree is closed,
        # and no folder is removed
        state = oke.load_state()
        state["jobs"]["fix-a"]["worktree"] = {"id": "w1:t4", "path": self.path("wt-old")}
        for job in ("fix-a", "fix-b"):
            state["jobs"][job]["phase"] = "done"  # an open job's id is refused before any of this
        oke.save_state(state)
        self.fake({"pane list": [self.panes(("w1:t4", oke.pm_dir(self.pm)))], "tab close": [J({})]})
        self.assertEqual(self.cli("worktree", "--remove", "w1:t4"), 1)  # w1:t4 is somewhere else now
        self.assertEqual(self.closes(), [])
        self.fake({"pane list": [self.panes(("w1:t4", wt))], "tab close": [J({})]})
        self.assertEqual(self.cli("worktree", "--remove", "w1:t4"), 1)  # closed, but its checkout stays
        self.assertEqual(json.loads(self.out), {"closed": "w1:t4", "checkout_left": wt})
        self.assertEqual(self.closes(), [["tab", "close", "w1:t4"]])
        self.assertTrue(os.path.exists(wt))
        # fix-b's fallback workspace was w2; after a restart w2 is the PM's workspace
        state = oke.load_state()
        state["jobs"]["fix-a"]["worktree"] = {"id": None, "path": self.path("wt-old")}
        state["jobs"]["fix-b"]["worktree"]["id"] = "w2"
        oke.save_state(state)
        pm = {"pane_id": "w2:p1", "tab_id": "w2:t1", "workspace_id": "w2", "cwd": oke.pm_dir(self.pm)}
        self.fake({"pane list": [J({"panes": [pm]})], "workspace close": [J({})], "tab close": [J({})]})
        self.assertEqual(self.cli("worktree", "--remove", "w2", "--job", "fix-b"), 0, self.err)
        self.assertEqual(self.closes(), [])  # the PM's workspace stays
        self.assertFalse(os.path.exists(wt))

    def test_a_tab_herdr_lost_is_never_oke_s_again(self):
        self.job("fix-a", "working")
        self.pm_pane("w1:p3")
        self.fake(self.opened("fix-a"))
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        wt = self.wt_path("fix-a")
        rt = runtime_herdr.HerdrRuntime()
        self.fake({"pane list": [self.panes(("w1:t4", wt))]})
        oke.forget_gone_tabs(rt)  # still there: kept
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["worktree"]["tabs"], ["w1:t4"])
        self.fake({"pane list": [self.panes()]})  # herdr restarted: no w1:t4
        oke.forget_gone_tabs(rt)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["worktree"]["tabs"], [])
        # the user opens a tab in the checkout and herdr gives it w1:t4: OKe leaves it open
        self.fake({"pane list": [self.panes(("w1:t4", wt))], "tab close": [J({})]})
        self.assertEqual(self.cli("worktree", "--remove", "w1:t4", "--job", "fix-a"), 0, self.err)
        self.assertEqual(self.closes(), [])

    def test_herdr_refusal_is_exit_1(self):
        self.fake({"agent focus": [E("agent_not_found")]})
        self.assertEqual(self.cli("attach", "nobody"), 1)


if __name__ == "__main__":
    unittest.main()
