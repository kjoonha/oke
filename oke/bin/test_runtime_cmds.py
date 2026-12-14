"""The runtime commands the skills call instead of herdr (runtime layer, step 2)."""
import io
import json
import os
import shutil
import unittest
from unittest import mock

import team as oke
import runtime_herdr
from test_oke import J, E, OK, SpawnBase  # noqa: F401


class TestRuntimeCommands(SpawnBase):
    def argv(self):
        return [c["argv"] if isinstance(c, dict) else c for c in self.calls()]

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

    def pathless_job(self):
        """Job fix-a of PM pm-toy, with no path yet: its PM works in its role's folder (never the job's own,
        which `job archive` moves)."""
        self.assertEqual(self.cli("pm", "add", "pm-toy", "--about", "the toy app"), 0, self.err)
        self.assertEqual(self.cli("job", "new", "fix-a", "--pm", "pm-toy"), 0, self.err)
        os.makedirs(oke.pm_job_dir("fix-a"))
        return oke.pm_dir("pm-toy")

    def test_a_job_pms_place_splits_next_to_a_pane_in_the_roles_folder(self):
        folder = self.pathless_job()
        self.fake({"pane list": [J({"panes": [{"pane_id": "w1:p1", "cwd": self.repo},
                                              {"pane_id": "w2:p3", "cwd": folder}]})],
                   "pane split": [J({"pane": {"pane_id": "w2:p4"}})]})
        info = oke.load_state()["jobs"]["fix-a"]
        self.assertEqual(oke.places().place_for_job_pm(oke.job_place("fix-a", info), None), "w2:p4")
        self.assertIn("--pane w2:p3", " ".join(self.argv()[-1]))

    def test_a_job_pms_place_opens_a_workspace_labelled_with_the_job(self):
        folder = self.pathless_job()
        self.fake({"pane list": [J({"panes": []})],
                   "workspace create": [J({"root_pane": {"pane_id": "w5:p1"}})]})
        info = oke.load_state()["jobs"]["fix-a"]
        self.assertEqual(oke.places().place_for_job_pm(oke.job_place("fix-a", info), None), "w5:p1")
        create = [a for a in self.argv() if a[:2] == ["workspace", "create"]][0]
        self.assertEqual(create[create.index("--label") + 1], "fix-a")
        self.assertEqual(oke.normalize_path(create[create.index("--cwd") + 1]), oke.normalize_path(folder))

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

    def test_the_shell_of_a_repository_workspace_opened_for_a_job_closes_with_it(self):
        # seen live: the repository's workspace, opened for a job's worktree, kept its first shell after the job
        self.job("fix-a", "working")
        self.fake({"workspace list": [J({"workspaces": []})], "pane list": [J({"panes": []})],
                   "workspace create": [J({"workspace": {"workspace_id": "w8"}, "root_pane": {"pane_id": "w8:p1"}})],
                   "worktree list": [J({"worktrees": []})], "worktree open": [self.WT_OPENED]})
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["worktree"]["spare"], "w8:p1")
        shell = J({"pane": {"pane_id": "w8:p1", "workspace_id": "w8", "cwd": self.repo}})
        # a shell the user took over stays: an agent runs in it, or it moved to another folder
        rt = runtime_herdr.HerdrRuntime()
        self.fake({"pane get": [shell], "agent list": [J({"agents": [{"pane_id": "w8:p1", "name": "mine"}]})]})
        self.assertFalse(rt.close_spare("w8:p1", self.repo))
        moved = J({"pane": {"pane_id": "w8:p1", "cwd": os.path.join(self.repo, "pkg")}})
        self.fake({"pane get": [moved], "agent list": [J({"agents": []})]})
        self.assertFalse(rt.close_spare("w8:p1", self.repo))
        self.assertFalse(self.closes())

    def test_the_spare_shell_closes_with_the_last_open_job_of_its_repository(self):
        # seen live: a job kept its worktree for a pull request; its PM's tab closed, the repository's shell stayed
        state = {"jobs": {"a": {"git_key": "k", "worktree": {"path": "wa", "spare": "w8:p1"}},
                          "b": {"git_key": "k", "worktree": {"path": "wb"}},
                          "c": {"git_key": "other", "worktree": {"path": "wc"}}}}
        with mock.patch.object(oke, "repo_dir", return_value=self.repo):
            self.assertIsNone(oke.hand_on_spare(state, "a"))  # b still works under that workspace: b gets it
            self.assertNotIn("spare", state["jobs"]["a"]["worktree"])  # the archive keeps none
            self.assertEqual(state["jobs"]["b"]["worktree"]["spare"], "w8:p1")
            del state["jobs"]["a"]
            self.assertEqual(oke.hand_on_spare(state, "b"), ["w8:p1", oke.native_path(self.repo)])
        closed = []

        class Rt(object):
            def close_spare(self, pane, folder):
                closed.append((pane, folder))
        with mock.patch.object(oke, "places", return_value=Rt()):
            res = oke.close_spare_of({"archived": "x", "close_spare": ["w8:p1", self.repo]})
        self.assertEqual(closed, [("w8:p1", self.repo)])
        self.assertEqual(res, {"archived": "x"})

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
        # herdr opened it between the list and the open: a tab there too
        self.fake({"workspace list": [self.root_ws()], "worktree list": [J({"worktrees": []})],
                   "worktree open": [J({"already_open": True, "workspace": {"workspace_id": "w5"},
                                        "root_pane": {"pane_id": "w5:p1"}})],
                   "tab create": [J({"tab": {"tab_id": "w5:t3"}, "root_pane": {"pane_id": "w5:p6"}})]})
        self.assertEqual(self.cli("worktree", "fix-a"), 0, self.err)
        self.assertEqual(json.loads(self.out)["id"], "w5:t3")
        # herdr refuses to open it there (a JSON error): a tab in the repository's workspace too
        self.fake({"workspace list": [self.root_ws()], "worktree list": [J({"worktrees": []})],
                   "worktree open": [E("worktree_not_found")],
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

    def test_removing_a_worktree_keeps_the_record_of_another_missing_one(self):
        # a worktree on a drive not mounted now looks missing: `git worktree prune` would forget it
        mine, away = self.path("wt-mine"), self.path("wt-away")
        self.git(self.repo, "worktree", "add", "-q", mine, "-b", "oke/mine")
        self.git(self.repo, "worktree", "add", "-q", away, "-b", "user/away")
        shutil.rmtree(away)
        runtime_herdr.remove_checkout(mine, self.repo, False)
        self.assertFalse(os.path.isdir(mine))
        listed = [oke.normalize_path(p) for p, _ in runtime_herdr.worktree_list(self.repo)]
        self.assertNotIn(oke.normalize_path(mine), listed)
        self.assertIn(oke.normalize_path(away), listed)
        # a missing folder drops only its own record
        runtime_herdr.forget_worktree(self.repo, mine)
        self.assertIn(oke.normalize_path(away), [oke.normalize_path(p) for p, _ in runtime_herdr.worktree_list(self.repo)])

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

    def test_herdr_refusal_is_exit_1(self):
        self.fake({"agent focus": [E("agent_not_found")]})
        self.assertEqual(self.cli("attach", "nobody"), 1)


if __name__ == "__main__":
    unittest.main()
