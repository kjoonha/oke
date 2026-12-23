# Start At The Worktree Top Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** `oke start --path <subfolder>` starts the session at the worktree's top and tells it to work in the subfolder.

**Architecture:** `launch.start` keeps `subfolder()` and `worktree_would_have()` (the refusal), but `cwd` is the worktree's top and `sub` only reaches `first_prompt`. The runtimes lose everything that placed a pane in a subfolder.

**Tech Stack:** Python (`oke/bin`), unittest.

**Spec:** `docs/superpowers/specs/2026-12-23-oke-start-top-design.md`

## Global Constraints

- The user's request is delivered as written (`record["request"]`, `request.md` unchanged).
- `--worktree here` behaves as before; the refusal of a missing subfolder is unchanged.
- Run only the related tests (`test_launch`, `test_hooks`). The full suite runs once, before the merge, after asking.
- No push.

## Review Focus

- `--path` at the repository top: the prompt has no subfolder line (`test_first_prompt_variants`).
- `--path` spelled another way (case, link): `subfolder()` is unchanged.

---

### Task 1: Start at the top, name the subfolder in the prompt

**Files:**
- Modify: `oke/bin/launch.py` (`first_prompt`, `start`)
- Modify: `oke/bin/runtime_herdr.py` (`open_worktree`, `_show_worktree`, `tab_in`, `worktree_create`)
- Modify: `oke/bin/runtime_bg.py` (`worktree_create`)
- Modify: `oke/bin/hooks.py` (`outside_worktree`, `permission_request`)
- Test: `oke/bin/test_launch.py`, `oke/bin/test_hooks.py`

**Interfaces:**
- Produces: `first_prompt(request, where, worktree, sub="")` (`where` is the session's folder, the worktree's top), `worktree_create(repo, branch, label, start=None)`, `open_worktree(root, path, label)`, `outside_worktree(tool_name, tool_input, root, windows=None)`.

- [ ] **Step 1: Change the tests.** `test_start_from_a_subfolder_...` becomes `test_start_from_a_subfolder_starts_at_the_top_and_names_the_subfolder`:

```python
top = rec["worktree"]["path"]
self.assertEqual(rec["cwd"], top)
prompt = self.rt.started()[4]
self.assertIn("- You work in %s. This git worktree (branch oke/a, from %s) is ready: work here, "
              "do not make another worktree.\n- Do your work in its subfolder apps/web.\n" % (top, base), prompt)
self.assertEqual(rec["request"], "r")
```

`test_start_bg_from_a_subfolder` expects `places == [rec["worktree"]["path"]]`. `test_first_prompt_variants` asserts `"subfolder"` is not in `full` or `bare`. `FakeRuntime.worktree_create` drops `sub` (and `reuse` too). Delete the three tests of the subfolder pane/tab and, in `test_hooks`, the relative-path-from-the-session's-folder test, plus helpers left unused.

- [ ] **Step 2:** `python -m unittest test_launch test_hooks` in `oke/bin`: the changed start tests FAIL.
- [ ] **Step 3: Implement** the signatures above. In `launch.start`, `cwd = made["path"]`; drop the `top_only` block. The prompt line is `- Do your work in its subfolder <sub with />.`, only when `worktree and sub`.
- [ ] **Step 4:** same command: PASS. `git grep -nE "top_only|tab_in|sub=" oke` shows nothing left.
- [ ] **Step 5:** Commit `fix(start): a start from a subfolder starts at the worktree's top and names the folder in the request`.
