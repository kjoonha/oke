# Orchestrator: writing the shared wiki

The shared wiki (`shared_wiki`, which `job new` prints) has the same layout as a PM's (see `${CLAUDE_PLUGIN_ROOT}/skills/pm/references/wiki.md`: `memory.md`, `pages/` with their `when:` lines, `index.md` and `log.md`, which OKe writes) and one more file:

- `user.md`: the user's stated preferences and corrections (at most 1,375 characters), one entry per line: "answers in Korean", "never push without asking". Every session's assignment snapshot holds it.

Change it only through `$OKE wiki ... --wiki shared` (never Edit or Write on its files), the same way a PM changes its wiki. Your writes need no job:

- The user tells you a preference, or corrects how OKe works for them: `$OKE wiki memory add --wiki shared --target user --text "<entry>"` (`memory patch` when it changes one that is there). Only what they said, in plain words; nothing you guessed.
- A fact for every PM: `$OKE wiki memory add --wiki shared --target memory --text "<entry>"`, or a page (`wiki read`, then `wiki write --wiki shared --from <file> --base <base> --note ..`, the page file under `$OKE_HOME/tmp/`; `wiki patch` for a small change). A guard lets you write files only in OKe's home (never a wiki) and in your own memory folder.

Add what a PM report's Learned (shared) states and you believe, and what the user tells you to keep. Fix a line that turned out wrong. No checkout or folder names or paths: facts about where one PM works stay in that PM's wiki, which it keeps (OKe refuses the path of an open job in the shared wiki). The PM's rules for what to write hold here too.
