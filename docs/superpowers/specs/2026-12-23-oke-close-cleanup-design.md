# `oke close`: say what it did, work from outside herdr, close the spare shell (draft)

**Why.** Three failures, each reproduced on a herdr server of its own:
- close of an ended session prints nothing;
- close of a herdr session from outside herdr ends in a `TypeError` (only `claude agents` is asked there,
  and it knows no pane id);
- the shell of a repository workspace opened for a session (`worktree.spare`) stays after the close.

**Goal.**
- **Messages.** A close says `closed X.`, or `X is not running: nothing was closed.`
- **Outside herdr.** A running herdr session's pane is asked of herdr, inside it or not. When herdr
  cannot be asked or does not show the pane, the close is refused with the reason and nothing is closed.
  For an adopted session outside herdr, its pane must also show an agent (pane ids repeat across
  herdr servers: a plain shell there is not ours).
- **Spare shell.** Every close of a herdr session, ended ones included, tries the `spare` of each record
  of the same repository. A spare is closed only when it is still the shell that was opened (its herdr
  terminal id is recorded at the start; records of earlier starts have none), is in the repository's folder, has no
  agent and is idle: the last line on its screen is a shell prompt. A busy or half-typed one stays, and the close
  says so. herdr refuses to close it while another worktree workspace of the repository is open: it
  stays quietly, and the last close takes it. A bare continuation prompt (`>`, `>>`, `>>>`, `...`) is busy. An
  ended session whose spare was closed reads `X is not running: closed the empty shell left in R.` A spare closed or found gone is cleared from its record.

**Approaches** (which shells to close). (A) Only idle ones, told by the screen: keeps a running command;
an unusual prompt is read as busy. (B) Folder and no agent, as a failed start does: simplest, kills a
running command. (C) Ask for child processes: exact, but code per platform (herdr's `process-info`
did not show a running `ping` on Windows). Picked: A.

**Not changed.** `release`, `attach`, a failed start's clean-up, and close of an adopted terminal session.

**Limits.** A screen whose last output line happens to end like a prompt (`>`, `$`, `#`, `❯`, or a `%`
not after a digit) counts as idle. Outside herdr, a session on a named herdr server is found only with
that server's `HERDR_SESSION`; OKe does not record it.
