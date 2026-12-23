# `oke start --path <subfolder>`: start at the worktree's top (approved)

**Why.** A session started in a subfolder does not get the repository's top `.claude/settings.json`
(permissions, hooks, MCP allow list).

**Goal.** With a worktree, the session starts at the worktree's top, and OKe's lines after the request
tell it to work in the subfolder. The user's request stays as written. Code that only served
starting in the subfolder is removed.

**Not changed.** `--worktree here` starts in the folder named, as before. A subfolder the new worktree
would not have is still refused before anything is made.

**Approaches.** (1) Keep that refusal (`worktree_would_have` stays): no session is sent to a folder
that is not there. (2) Drop it: less code, but the session finds out only after it started.
Picked: 1.

**Removed.** `tab_in`, `top_only`, the `cwd` argument of `open_worktree`, the `sub` argument of both
runtimes' `worktree_create`, and the `cwd` argument of `hooks.outside_worktree` (the session's folder
is now the worktree's top). A session an earlier OKe started in a subfolder has its relative paths
read from the top too: a `..` then reaches outside sooner, but a link in that subfolder that leads out
of the worktree is not seen for a relative path through it.
