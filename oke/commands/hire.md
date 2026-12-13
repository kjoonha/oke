---
description: Hire a PM for a role (a name, a soul and a memory of its own) and offer to work as it in this session. Basic mode.
disable-model-invocation: true
argument-hint: <the role, in the user's words>
---

The user wants a PM for the role in `$ARGUMENTS` (none given: ask what role in one line). A PM is a name with its own soul (what it is for) and memory (what it has learned). Several near-duplicate PMs scatter that memory: reuse is strongly preferred, and make a new PM only when no existing one is the role.

`$OKE` stands for `sh "${CLAUDE_PLUGIN_ROOT}/bin/oke"` (it picks python3 or python itself): write it out in each command, never as a variable. Run `$OKE pm list` (JSON): per PM `name`, `about` (its soul), `memory_lines`, `knows` (it learned something), `learned` (its newest three learned lines), `open_jobs`.

1. A PM that looks like the role (by name, soul, memory or learned lines): ask in one `AskUserQuestion` popup, in the user's language, with the PM's soul and memory size in the question. Options: "Use <pm> as it is" (recommended), "Rename it to <suggested name> and update its soul" (offer this only when the PM has no `open_jobs`), "Create a new PM". Rename: `$OKE pm rename <old> <new>`, then `$OKE pm soul <new> --about "<soul>"`.
2. None looks like it: create it, no question. `$OKE pm add <name> --about "<soul>"`: name in lowercase letters, digits and `-`, at most 24, starting with a letter; soul at most 200 characters, in the user's words. Tell the user the name and soul in one line.
3. Offer to work as it in this session. The session id is in the SessionStart context ("OKe session id: ...", "This session (id ...)" or "(session id <id>, ...)"). If the context says the session already works as a PM X (and X is not the PM chosen), ask "Already working as X; switch to <pm>?" and run `be` only on yes; otherwise ask "Work as <pm> in this session?" (yes first). Both are one `AskUserQuestion`. Yes: `$OKE be <pm> --session <id>`, then work from the snapshot it prints. No id in your context: do not bind, and say the user can start a new session and say they want to work as <pm>.
