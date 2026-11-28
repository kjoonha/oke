# PM: kind: curate

The user asked to clean up your wiki. Nothing in your jobs' paths changes. First `$OKE job answer <job>`: the job ends with its report and no plan, and your wiki writes count. `$OKE wiki status --job <job>` lists each page with its size, `uses`, `idle_days`, `wrong` and `state` (`stale` after 14 days unread, `archive_due` after 30, `pinned`), and the sizes of `memory.md` and the other files. Change the wiki as `${CLAUDE_PLUGIN_ROOT}/skills/pm/references/wiki.md` says. In this order:

1. Pages with `wrong` above 0: fix them or archive them.
2. Pages that say the same thing: write the merged page with `--merging <other page>` for each page merged in, then archive those (`--reason "merged into <page>"`).
3. `memory.md` entries that are wrong, repeat a page, or no longer hold: `$OKE wiki memory patch` or `memory remove`.
4. `$OKE wiki prune --job <job>` lists the pages no report marked as read and nobody wrote for 30 days (OKe archives them by itself at the next `job archive` or within a day); `$OKE wiki pin <page> --job <job>` the ones that must stay, then `$OKE wiki prune --job <job> --apply` for the rest.

Report `done` with what changed.
