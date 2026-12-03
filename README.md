<h1 align="center">OKe</h1>

<p align="center">
  <b>English</b> | <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <a href="https://github.com/kjoonha/oke/actions/workflows/ci.yml"><img src="https://github.com/kjoonha/oke/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fkjoonha%2Foke%2Fmain%2Foke%2F.claude-plugin%2Fplugin.json&query=%24.version&label=version&color=7a4fd1" alt="version">
  <a href="https://github.com/kjoonha/oke/stargazers"><img src="https://img.shields.io/github/stars/kjoonha/oke?style=flat&logo=github" alt="GitHub stars"></a>
  <a href="https://github.com/kjoonha/oke/commits/main"><img src="https://img.shields.io/github/last-commit/kjoonha/oke" alt="last commit"></a>
  <img src="https://img.shields.io/badge/Claude%20Code-plugin-d97757" alt="Claude Code plugin">
  <img src="https://img.shields.io/badge/python-3.6%2B%20stdlib%20only-3776ab?logo=python&logoColor=white" alt="Python 3.6+, stdlib only">
  <img src="https://img.shields.io/badge/platform-Linux%20%7C%20Windows-555" alt="Linux | Windows">
</p>

<p align="center">
  <img src="docs/oke-band.svg" alt="The OKe characters at work: orchestrator, PM, worker and reviewer in the disco, slime and mushroom themes">
</p>

<p align="center">
  A Claude Code plugin that gives roles a soul and a memory that grows.<br>
  A role is a PM: a name, a <code>soul.md</code> (what it is for) and a memory of the facts, conventions and traps its sessions learned.<br>
  Basic mode needs no command: install OKe, then use Claude as usual.
</p>

## Requirements

- Claude Code 2.1.322 or later (a version with mod support)
- Python 3.6 or later (standard library only) and git
- One place to run the agents:
  - herdr 0.9.5 or later (agents run in herdr panes), or
  - neither: agents run as background `claude --bg` sessions. A background session cannot answer the trust dialog, so open `claude` once in the OKe home (`~/.oke`) and in each git checkout or folder a job works in, and accept it.

## Install (online)

```
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

Update: `claude plugin marketplace update oke`, then `claude plugin update oke@oke`.

## Install (offline, e.g. an air-gapped cluster)

On a machine with internet, make one bundle. This folder is the whole install (no packages, no daemon, no database). `core.autocrlf=false` keeps LF line endings even when you build it on Windows.

```
git -c core.autocrlf=false archive --format=tar.gz -o oke.tar.gz HEAD .claude-plugin oke
```

On the target machine (Linux; tcsh works too):

```
mkdir -p ~/.claude/plugins/marketplaces/oke && tar xzf oke.tar.gz -C ~/.claude/plugins/marketplaces/oke
claude plugin marketplace add ~/.claude/plugins/marketplaces/oke
claude plugin install oke@oke
```

This is the same place a marketplace from GitHub lives. The plugin is read from this folder, so do not delete it (`claude plugin marketplace remove oke` removes it with the marketplace). For a new version, unpack it into the same folder again and run `claude plugin marketplace update oke`.

## Basic mode

Open Claude Code in any folder. There is nothing to run.

- **A session picks its PM.** At session start the session sees the roster of PMs (each name with its soul). It judges from the nature of your request, never from the folder alone, which PM fits, binds itself to it (`oke be <pm>`), works with that soul and memory, and tells you in one line which PM it works as. When none fits, it works plainly. Ask it to work as a PM and it binds itself to that one. With no PM at all it sees only its session id. `oke be --none --session <id>` unbinds a session.
- **Memory grows by hooks, not by the agent.** The Stop hook (each time the transcript has grown by `learn.every_kb` KB, default 200), PreCompact and SessionEnd start an extractor in the background: `claude -p` on `learn.model` (default `sonnet`), with no tools, reading a condensed transcript and the current text of the PM's pages the session opened (a line of one that the session showed wrong it fixes in place). It proposes what the next session of the PM should know: build and test commands, conventions, traps, your corrections, and the steps of a job it will do again (a page whose `when:` line names the job); nothing about a one-off task. A curator is the only writer. It puts the facts into the PM's wiki under `~/.oke/wiki` (`wiki_path`): `soul.md`, `memory.md` (short facts, at most 2,200 characters), `pages/<name>.md` (a topic each), and the shared `user.md` (your preferences for every PM). It also takes out an entry the session showed to be wrong or no longer true (the extractor names it; at most 3 per extraction), and the band shows it as `removed: ...`. A page written shows in the band (and in `learned.log`) as one line: `page <name>.md: <its when: line> (N lines)` for a new page, `page <name>.md: <first new line> (+N lines)` for added lines. It refuses duplicates, writes over a cap, and text that reads like a prompt injection. A hook returns at once and never blocks a turn.
- **PMs are reused.** The first PM is created automatically from the first session that teaches something. After that the curator maps a proposed new PM onto an existing one whose soul is close, and creates one only when none is.
- **Sessions share it.** Another session bound to the same PM gets what was learned elsewhere with its next prompt (the newest ten facts).
- **Where to see it.** The band line above the prompt of a bound session (`✦ <pm> · learned N today`; click it to list the last facts), `/oke:board` (and `oke board`), which lists each PM's newest learned facts, and `oke learned` (`--pm`, `--since`, `--limit`, `--json`) from a shell. `oke pm list --json` gives each PM's soul, memory size and newest learned facts.
- **Another PM, as a subagent.** In a session bound to a PM, name another PM in your request and the session runs it as a subagent with the preamble `oke be <pm> --subagent` prints (its soul and snapshot) at the top of the Agent prompt. What that subagent learns goes to that PM.
- **`/oke:hire <role>`.** Looks for a PM that fits the role. When one does, it asks whether to use it as it is, rename it (and update its soul) or create a new one; when none does, it creates one (`oke pm add <name> --about "<soul>"`). Then it offers to work as that PM in this session.
- **No permission guards.** Basic mode adds none: your own permission mode applies, and OKe refuses nothing in a session.

## Team mode

`/oke:team` turns the session into an orchestrator that runs several PMs at once, each in its own pane, with work and review subagents. It works with no PM: the orchestrator makes the first one itself. Its agents learn through the same hooks as basic mode: a PM's session and its work subagents learn into that PM (its planners, reviewers and readers do not); the orchestrator learns nothing.

Team mode starts its agents with bypass or dontAsk permissions, so that many background agents do not flood you with prompts. In return its hooks keep two safety blocks in every team-mode session (the orchestrator and the PMs, and their subagents; a session with no role is never refused anything by OKe):

- **Destructive git.** Force, delete, mirror and prune pushes, `reset --hard` and `--merge`, forced `clean`, `checkout -f`, `switch -f`, `branch -D`, `stash drop` and `stash clear`, `update-ref -d`, `filter-branch`, `filter-repo` and `worktree remove --force` are refused to the orchestrator and to a PM itself (and to a session OKe started that has no role yet), in Bash and in PowerShell. A job's work subagent is refused none of it. The orchestrator also never commits, reverts, cherry-picks, merges, applies a patch (`am`) or rebases, and a PM never commits (it may rebase a worktree); a job's work subagent commits when you asked for a commit. A PM itself never switches a branch (`switch`, `checkout -b`). A PM's other subagents (planning fork, planner, researcher) get the PM's git refusals, and also these: git that changes state (`add`, `commit`, `checkout`, `restore`, `stash` except `list` and `show`, `worktree add` and `remove`, config writes, notes, `submodule`, `sparse-checkout`), any push, installs, and git or installs hidden behind `cmd /c`, `bash -c` or `powershell -c`. The review subagent has every tool and is read-only by its instructions; OKe does not refuse it anything.
- **Your decisions.** A model's command that would record an approval as yours (`oke answered`, `oke job approve`) is refused; only your popup answer approves.

<p align="center">
  <img src="docs/oke-org.svg" alt="Org chart: you talk to the orchestrator; it hands each job to the PM you pick; each PM has a work subagent and a review subagent in its own session. Assignments flow down, reports flow up.">
</p>

### Start and manage

Start Claude Code in a herdr pane or a plain terminal, and run `/oke:team`. That session becomes the orchestrator. Tell it what you want done. If the session was cut off, run `/oke:resume`.

`oke status` prints JSON whose top-level keys are always there (`herdr`, `state_recovered`, `orchestrator_conflict`, `pms`, `jobs`, `orphan_job_dirs`, `kept_worktrees`; empty or null when there is nothing). `oke status` (and `oke board`) work from any terminal: they read the runtime the orchestrator chose. Outside that runtime's terminals (for example a plain shell while OKe runs in herdr) they only report; nothing can be started from there.

Things you can say along the way:

- `hold <job>`: set a job aside. Its agents are closed; its worktree and branch stay.
- `continue <job>`: bring a held job back; the PM restarts what it needs.
- `cancel <job>`: drop it.
- A new request that goes on from an earlier job: the orchestrator offers to continue it (`continue <job> (branch oke/<job>)`). An open job takes the request as new requirements; a finished job whose branch is still there gets a new job whose branch starts from that branch, so merging the new branch brings both.
- Remove a finished job's worktree and branch: `oke job clean <job>` (it runs `git worktree remove` and `git branch -d` and passes git's refusal on, for a changed worktree or an unmerged branch; `--force` maps to git's `--force` and `-D`).

### How it is organised

- **Orchestrator**: the Claude Code session you talk to. It asks you about a job (an interview, whatever the job's size) only when your words name nothing concrete (a path, a file, a function, an error text, a command or numbered steps) and do not say not to ask, asks you to approve plans, tells you which branch to merge when a job is done, and keeps the queue.
- **PM**: a named role (`backend`, `docs`, ...), the same PMs basic mode keeps. A PM is only a name: it owns no folders. With no PM yet, the orchestrator makes the first one from your request and tells you in one line. The orchestrator gives a job to the PM you named, or to the only PM that has worked on the path you said; otherwise it asks you which PM takes it (every PM plus "New PM"; recommended is the PM that worked on that path). Each job changes one path, a git checkout or a plain folder. The PM finds it while planning, from your words, its wiki and its places (the paths of its earlier jobs), and asks you when none shows it. A PM's session can read the whole file system, so it can look anywhere; it writes only where the guard below allows. Work across several paths becomes several jobs: the PM splits them off and the orchestrator tells you. It has a fork of itself draft the plan in the background (the planner subagent where the Agent tool refuses a fork; a small job's short plan it writes itself), checks it, calls its work subagent and its review subagent, and reports the job done only after the review passed (a small job with a Check command has no review). When a review passes and nothing else is left (no commit or push asked), OKe writes the PM's done report itself from the work and review answers, so the PM does not wake for it.
- **Wikis**: each PM keeps its own wiki (`<wiki_path>/pms/<pm>/`), and the orchestrator keeps a shared one (`<wiki_path>/shared/`). A wiki holds `memory.md` (short facts, one per line, at most 2,200 characters), `pages/<name>.md` (one topic each, at most 6,000 characters, starting with a `when: <when to read it>` line) and an `index.md` OKe builds from those lines; a PM's wiki also holds `soul.md`, what the PM is for in your words (`oke pm add <name> --about "..."`, at most 200 characters; `oke pm soul` changes it), and the shared one `user.md`, your preferences and corrections (at most 1,375 characters). They change only through `oke wiki` (`memory add|patch|remove`, `read`, `write`, `patch`, `archive`, `pin`), which refuses a write over a cap (listing what is there), a near-duplicate line, and text that reads like a prompt injection or holds invisible Unicode, and logs each change in `log.md`. What a PM's sessions learn is written into its wiki by the learning hooks (see Basic mode). Every session's assignment ends with a snapshot of the wikis (`user.md`, both `memory.md` and both `index.md`, and for a PM its `soul.md`), frozen for that session. A page no report marked as read and nobody wrote for 30 days goes to the wiki's `.archive/` (pinned pages stay), on `oke job archive` and at most once a day.
- **Work and review subagents**: a PM's subagents (`oke:worker`, `oke:reviewer`), run inside the PM's own session, for every job (a `small` job with a Check command has no reviewer); no worker or reviewer pane is ever started, so each PM has one pane. The work subagent gets the user's words, the plan and the job's folder, does the work, runs the check command and answers; the review subagent reviews the diff and answers. OKe saves each answer as the job's report (`jobs/<job>/<job>-w/report.md`, `jobs/<job>/<job>-rv/report.md`) and records each subagent's id with its job (`oke status` shows them), so the guard knows which one may write after a mod reload. A work subagent that finds the plan wrong stops and answers; the PM decides. A PM restarted after a crash continues a job whose subagent ended with its old session with a new one, given the changes the last answer named and the job's diff. OKe never commits, merges or pushes by itself: a job's changes stay uncommitted where it worked, unless you asked for a commit or a push (in your words for the job, or later while the job is open; after it is done, a commit you ask for is a new small job, "commit job <job>'s changes"). Then the PM's work subagent commits, and pushes with a plain `git push`, after the review passed, when the PM tells it to. When a job is done, you are told where its changes are: the folder, the branch if any, the files changed, and whether they are uncommitted or committed. The two safety blocks above apply to all of them.
- **Where a code job works**: its PM decides, and the plan's `## Workspace` says so in free text that OKe shows but never reads, so you see it before approving: the folder, in place (the main checkout, or a linked worktree you name) or in a new worktree (branch `oke/<job>`, started from an earlier job's branch when the job continues it), and why. The PM picks a new worktree, or asks you, when you have uncommitted work in that folder or another open job works there. OKe does not queue two jobs in place in one folder: the brief names the other open jobs in place there, and `job phase done` counts their edits as changes after the review and says so. Under herdr a worktree sits in `~/.herdr/worktrees/<repository>-<hash of its path>/oke-<job>` and opens as a tab named after the job in the workspace of a pane in the repository (your checkout), else in its PM's workspace, else in a new workspace. In place, your uncommitted files stay yours: a commit you ask for holds only the files the job changed. The review diffs the files the job changed against your last commit (`git diff HEAD`), so your own uncommitted edits in those files show in it too. Before the approval question, the orchestrator shows the plan's main parts in the chat (`oke job brief <job>`: the absolute path first, a `direct:` line for a folder not in git (its files change in place, with no undo), then the impact elsewhere, the workspace, approach, criteria, check command and steps).
- **What a job hands over**: reviewed changes in the job's checkout, in its worktree on branch `oke/<job>` (for you to take: `git merge oke/<job>` once they are committed), or in a plain folder; or an answer. A job's worktree stays after the job until you say to remove it (`oke job clean <job>`). A job that turns out to need no change is reviewed (the review confirms that every criterion already holds) and reported done, saying no change was needed.
- **One flow for every request**: a question and a change start the same way. The PM investigates read-only (nothing in the job's path may change before you approve a plan), then either answers you in its report, with no plan, approval, worktree or review, or plans the change, which you approve, then the work subagent works, the review subagent reviews and the PM reports it done. "Find out why and fix it" goes straight on to the plan. A question the PM must ask you comes as a popup in your language, one at a time: which job (in your own words), what to decide, and what happens with each option, written as what you get (which files, where, committed or not), never as OKe settings. When an OKe rule, not your choice, blocks the work, the orchestrator says so plainly: that is a bug to report to OKe's maintainer.
- **Size**: `oke job triage` guesses a job's size from your words: `small` for a request that starts with `quick:`, `simple:`, `tiny:`, `minor:`, `small:`, `just:` or `only:`, or names a typo, a rename or a one-liner (오타, 이름 바꿔, 한 줄); `large` for a refactor, a migration, the architecture or the entire codebase (리팩터, 마이그레이션, 구조, 전체), or more than 200 words; else `normal`, a short request too. The PM decides the size: small is one function-level change in files that exist, with no new file and no new or changed interface (a command, its options or output, an API, a screen). The size only shapes the plan: a small job has no planner (the PM writes its few-line plan). Every size is worked the same way, by the PM's work subagent. Normal and large jobs, and a small job whose plan has no Check command, are reviewed by its review subagent; a small job with a Check command is not (the size its approved plan says and the Check command it went to work with count: an approved job never becomes small, and one whose Check command changes after is reviewed, and so is one whose change adds a file or adds and removes more than 20 lines): its work subagent's run of the command is the check, and as it answers done with Check output that shows the command passing (its last line `exit code: 0`) OKe reports the job done for the PM when nothing else is left (no commit asked, changes made, no peer answers owed) and OKe can tell the job's files. In a job's own worktree those are every changed file; in place, OKe records the folder as each job's first work subagent starts, and the job's files are those git shows changed since, apart from files that were changed before and are as they were then (OKe keeps each one's content hash: one that changed since is the job's too, and its reviewer is told that its diff holds the earlier changes; when one of them is back as the last commit has it, OKe cannot tell, and the PM reports; so it does for a job that worked before OKe recorded its folder, and while another open job works in place in the same folder, or one did since the job's work started). Such a job is done only with that passing Check output; one whose check does not pass, also for a reason the job did not cause, is done after a passing review.
- **Approval**: before a plan reaches you, OKe checks it (a check command, acceptance criteria, a path, and the other PMs asked when it changes what their code may use) and sends a plan that misses one back to its PM. A plan waiting for you comes only through the orchestrator: it shows the plan's brief in the chat and asks in a popup. Only you approve: once you answered a popup, the mod runs `oke answered` with a token only OKe's mod holds, in its memory; a popup answer approves only the plans that popup showed (its question names the job), as they were then; OKe keeps only the token's hash and refuses these commands without the token, so a model's shell cannot run them. Claude Code started again in the same session (`--resume`) gives the mod a new token, and its first tick records that one in place of the old. The approval popup offers approve, "Approve, and don't ask again for this job", or discussing it in the PM pane. Changes you want, you type under Other: they go to the PM at once, and it revises the plan. "Don't ask again" (`oke job auto <job>`; the orchestrator runs it, with no popup, when it judges from your words that you said not to ask for this request, in any wording; a prompt that starts with `auto:` always counts; words that describe the program, such as "deletes files without asking", do not) takes that job's plan approvals from then on and the PM questions that have a recommended option without asking, and tells you in one line (OKe hands such a plan to its PM itself, as the user's approval, as the PM reports it, so the PM starts the work in the same turn; the orchestrator hears of it with its next prompt); a question without a recommended option, a question about your own files or about more review rounds, a dialog, a pull request and anything that deletes work are still asked. A PM that died (`gone`) while every job of it that is not held or finished is on "don't ask again" is resumed once without asking, as with `autonomy` `full`. A request that says not to ask is handed over whole: no interview, and every popup before the job reaches its PM (which PM, a new PM) takes its recommended option and tells you in one line; the PM plans from your words as they are and writes what it assumed in the plan.
- **Messages**: a message to an agent waits in its inbox (`$OKE_HOME/inbox/<agent>/`) and is typed in as soon as that agent's turn ends, even while its background subagents or tasks still run and whatever its prompt box holds. A PM busy with one job's review therefore still takes the next job. A PM's mod looks at its inbox every 10 seconds on a timer of its own. Mail that waits past half a minute gets a line in `$OKE_HOME/inbox/<agent>/deliver.log` saying what holds it (the PM is in a turn, an Esc, an API error retry, `oke tick` failing or running long), and another when it went in. Mail that waits two minutes shows on the board under its PM's name (`✉ mail to its PM waits 3m: <why>`) and in `oke status` (`mail waiting 3m (<why>)`). A PM starts with its skill and standing assignment in its system prompt, and its first job's message in its first prompt, so its first turn works on that job. A message that names a job's assignment brings it along (and for a plan, the intake and the job's path), so the PM need not read them first; a plan's message holds its intake (up to 1,500 characters, else where it is), path and size guess itself, also when it is typed into the PM's pane or its first prompt. The orchestrator's mod waits on every PM with open jobs and hands the orchestrator what each wait returns together with the queue (`oke pending --full`: each plan's brief, each report's text). A PM that ends a turn owing a job its report, or writes one OKe cannot read, is told once by OKe itself (`Job <job>: continue`, or what to rewrite); the orchestrator hears of it only when that did not help. OKe writes a PM's `waiting` report for it as the PM starts a subagent for the job (every subagent prompt names its job) or writes to one, records a plan's path and size and writes its `done` report (`oke job planned`), and writes each review round's assignment with the diff's text, each new file whole, the work subagent's latest Check output (each cut at a size cap, with a note naming the file to Read) and the earlier findings as the PM calls its reviewer (`Review job <job>.`, with the files and earlier findings in the prompt; refused while the job's review subagent has not answered). When a work subagent answers done and the job needs its review (not a small job with a Check command, Check output given, not an answer that no change was needed, its last review did not pass, the round limit not reached), OKe writes that round itself (`oke job autoreview`: the files git shows the job changed, the last review's findings, the work subagent's answer and the language of your words) and starts the reviewer, so the work answer wakes no PM; when OKe cannot tell the job's files, or the job changed none, the work answer goes to the PM. Its prompt tells the reviewer the language of your words by name (Korean, Japanese, ...) where their script shows it, and the three lines its answer starts with (`type: done`, `seq: <round>`, `---`); an answer that starts at its `verdict:` line is still saved as the review, with those lines added. A review OKe starts sends the PM no completion notification: when OKe does not finish the job from the review's answer (changes, a refusal, no report it can read, an error), OKe types a prompt into the PM with the report's path, its verdict and why OKe did not finish the job (or the answer as it came), at once when the PM is idle, else as its turn ends. OKe's notes for the PM ride in the text of every prompt OKe types in. A PM whose report waits on a subagent that has ended is woken by its mod after a minute, told by the orchestrator's wait after three (`stalled again <job> <id>` only when that did not help), and listed as `stalled` in the orchestrator's queue after five. The orchestrator hands a job over in one command (`oke job give <job> <kind>`: the phase, the assignment, the PM running, the message) and finishes it in one (`oke job finish`). A done report `job finish` takes (its review passed, or an answer) OKe finishes itself as the orchestrator's wait sees it, and hands the orchestrator the report to tell the user: when it comes while the orchestrator's turn runs, once that turn ended (with your prompt, while you are typing one).
- **Checks**: the plan names numbered acceptance criteria (`## Acceptance criteria`) and one check command (`## Check command`, in backticks), or `none (<why>)` when no command can check the change (then no command runs, and the review's grade of every criterion is the check). The reviewer grades each criterion `VERIFIED`, `PARTIAL` or `MISSING`, with its evidence; any `PARTIAL` or `MISSING` sends the work back. Beyond the criteria, the reviewer reads the change for robustness. Each finding is `[important]` (wrong behaviour, a missed requirement, an untested risky branch, an unhandled edge case or input, a failure path that loses or hides an error, a missing test for new logic) `[suggest]` (a cheap improvement) or `[pre-existing]` (a problem the change did not introduce, named in the done report). An `[important]` finding sends the work back (OKe reads a `pass` that holds one as `changes`); `[suggest]` findings go with it, for the work subagent to fix when small or say why not. Rounds go on until a review has no `[important]` finding, for at most 5 review rounds (`max_review_rounds`); after that, or as soon as a finding comes back, the PM asks you. The reviewer always runs on `models.reviewer`: a PM cannot pick a cheaper model for it. The approval question says how the job is checked: "checked by: `<command>`" or "checked by review only (no command): <why>". The work subagent runs the check command on its work, and the review reports its result (`## Check command`) as the work subagent's claim, which nobody runs again: the reviewer grades a criterion `VERIFIED` only when the code it reads shows it too; a check command whose output shows a failure is `verdict: changes`. The reviewer is read-only: it reads the diff and may run read-only commands (such as `git diff` or `git log`), but it never runs the check command and changes nothing. The check command must not install or change dependencies. A job is done only when its last review passed (an answer needs none; a small job with a Check command needs its work subagent's Check output to show the command passing instead). After a review passes, the PM and its work subagent change none of the job's files: a change after it, even a small fix, needs a new review round.

Agents talk through files under `$OKE_HOME` (default `~/.oke`), so a crash loses no state. After a terminal, Claude Code or the whole app dies, `/oke:team` finds the open jobs and asks, per job, whether to **resume**, **hold** (set it aside, keep its worktree and branch) or **archive** it.

Under OKe's home, a PM may Edit or Write only in its own folder and its open jobs' folders (never the files only OKe writes, such as `interview.json`) and OKe's `tmp/`, never in a wiki (`oke wiki` changes those), and always in its own memory folder. A PM's work subagent writes anywhere except OKe's own files under OKe's home, the wikis and the files only OKe writes, while its job is in phase `working` or `reviewing`; it may commit and plain-push when told, run destructive git when the job needs it, but not switch branches. The review subagent runs read-only commands only: it writes only its own `jobs/<job>/<job>-rv/` folder, starts no agent, uses no MCP tool, installs no package and posts nothing to GitHub. The PM's other subagents (its planning fork, the planner and researcher, Explore, general-purpose) may not write. A PM's subagents start no work or review subagent of their own: only the PM does. The PM itself and the orchestrator may not change a job's files, and a hook refuses their Edit, Write and common Bash writes (a redirect, `sed -i`, `tee`, `Set-Content`, `Out-File`, a `cp` or `mv` target). A job's scope is its path, never the git repositories below a folder job's folder or links that lead out of it. Folder jobs change files in place, with no backup.

PMs: say "add a PM", "rename PM <x>" or "remove PM <x>". A PM with open or held jobs is removed only after you agree to cancel those jobs (its wiki is set aside as `pms/<name>.removed-<time>`); a PM is renamed only while it has none; its finished jobs carry over to the new name. `oke pm list` shows them from a shell.

### The board

`/oke:board` opens a live board beside the orchestrator (`oke board` prints the same in a shell; `oke board --full` with every job open). At the top, what waits on you: "To do for you: N approvals · N questions", each with its job. Then each PM's section (a `learned:` line with its newest learned facts comes first), its header (`▾ ▍<PM> PM●`) folding the whole section to one line with its number of jobs, how many are being worked on and how many wait for you (the fold is kept); a spinner turns beside a PM and beside a job while someone works on it now (the PM's session or the job's work or review subagent runs; not while it waits for you or is on hold). Under it one card per job: first its name, how long its step runs and what it waits on ("⏵ auto" for a job that approves without asking); then its goal in one line (the first line of Desired result); then, while it runs, "▸ now:" with what it does now (its PM's task in progress for it, else what the PM waits on, else its line in the PM's `## Now`); on a finished job, "✓ result:" with the first line of its PM's done report `## Summary` (all of it when the card is open); then "▸ You said", which opens to your words for the job; then all its steps (`plan › approve › work › review › done`; an answer: `plan › answer › done`) with the one it is on colored (in the shell, in brackets). Open the card for the job's size, the absolute path it works in, its PM (its cost and todos) and its work and review subagents (working while one runs, off once it answered). In the shell your words are cut at 100 characters, and a last line says when `oke board --full` would show more. A finished job keeps its card, on `done`, with its work and review subagents (off), until you press the ✕ at its top right (`oke job dismiss <job>` in a shell); its archive stays. A cancelled job leaves the board.

```
╭───────────────────────────────────────────────────────────╮
│ ✦ To do for you: 1 approval · 0 questions                 │
│ ▸ add a CSV export to the report page: approve the plan   │
╰───────────────────────────────────────────────────────────╯
▍backend PM○
╭───────────────────────────────────────────────────────────╮
│ csv-export · 3m approve the plan  ▸                       │
│ a CSV export on the report page                           │
│ ▸ You said                                                │
│ plan ›  approve  › work › review › done                   │
╰───────────────────────────────────────────────────────────╯
╭───────────────────────────────────────────────────────────╮
│ login-slow  ✓ done  ▸                                  ✕  │
│ why the login takes five seconds                          │
│ ✓ result: a cache miss on every request; fixed in auth.ts │
│ ▸ You said                                                │
│ plan › answer ›  done                                     │
╰───────────────────────────────────────────────────────────╯
```

## Scheduled runs: `/oke:automate`

Run `/oke:automate` in any Claude Code session and say what should run and how often. Claude asks for the prompt, the folder, the schedule, the permission mode and optionally the model, shows the setup, and registers it: with `crontab` on Linux and macOS, with Task Scheduler (folder `OKe`) on Windows. At each scheduled time a background session (`claude --bg`, named `auto-<name>-<MMDD-HHMMSS>`) starts in that folder with the saved prompt; watch it with `claude attach <session>` or list sessions with `claude agents`.

- Schedules (local time): `every 30m`, `every 2h`, `daily 09:00`, `weekdays 09:00`, `weekly mon,thu 09:00`, and `cron <five fields>` outside Windows.
- The folder must be one Claude Code already trusts: a background session cannot answer the trust dialog.
- Nobody answers a scheduled session's dialogs. With the user's default permission mode it waits at its first dialog until someone attaches; a run is skipped while the previous run of the same automation still works or waits.
- The computer must be on at that time; on Windows the user must be logged in (the task also runs on battery). On Linux and macOS a run gets the PATH and locale the shell had when it was registered; on Windows it gets the user's login environment.
- Each automation is a folder `$OKE_HOME/automations/<name>/` (`automation.json`, `prompt.md`, and `run.log` with one line per run, manual ones included). `oke automate list`, `oke automate run <name>` (one run now) and `oke automate remove <name>` work from a shell too.

## Settings: `~/.oke/config.json`

Optional. Only the values you set override the defaults.

OKe keeps its files in `~/.oke`. To use another folder, set `OKE_HOME` in the `env` of `~/.claude/settings.json` (`"env": {"OKE_HOME": "D:/oke"}`): every agent OKe starts gets it there.

```json
{
  "autonomy": "balanced",
  "wiki_path": "~/.oke/wiki",
  "models": {"pm": "opus", "reviewer": "opus"},
  "interview_threshold": 0.2,
  "interview_max_rounds": 10,
  "lean_launch": true,
  "effort": {"pm": "high"},
  "theme": "disco",
  "learn": {"model": "sonnet", "every_kb": 200}
}
```

- `learn`: how sessions are learned from. `model`: the model that reads a session and proposes facts (default `sonnet`; `opus`, `sonnet`, `haiku` or a full model id). `every_kb`: the KB a transcript grows by before the Stop hook extracts mid-session (default `200`); PreCompact and SessionEnd always extract.
- `theme`: the characters in the band above the prompt. Each role has its own shape or colour.
  - `disco` (default): blobs in headphones. Orchestrator purple, PM blue, worker green, reviewer orange.
  - `slime`: bouncing slimes. Orchestrator green, PM blue, worker pink, reviewer yellow.
  - `mushroom`: bouncing mushrooms. Orchestrator purple, PM blue, worker orange, reviewer green.
  - `cute-dog` (floppy-eared puppy) and `cute-cat` (kitten): tails wag, ears twitch, they blink and curl up to sleep. Each role has its own coat.
  - In the disco colours (orchestrator purple, PM blue, worker green, reviewer orange): `ghost`, `robot`, `frog`, `penguin`, `bunny`, `bear`, `duck`, `octopus`, `alien`, `cactus`, `jellyfish`, `fox`, `panda`, `hamster`, `owl`, `whale`, `dino`, `star`, `pixel-heart`, `coffee`, `onigiri`, `axolotl`, `bee`, `snail`, `chick`, `sakura`.
  - `claude`: square critters with arm nubs and four legs that throw their arms up while working. Orchestrator Claude orange, PM blue, worker green, reviewer cream.
  - Palette variants: `pastel` (bunnies), `candy` (hearts), `ocean` (whales), `autumn` (foxes), `midnight` (owls).
  - Colour schemes, with role colours from the scheme's own palette: `tokyo-night`, `catppuccin` (mocha), `github` (dark), `dracula`, `nord`, `gruvbox`, `solarized`, `one-dark`, `monokai`, `rose-pine`, `everforest`, `kanagawa`, `ayu`, `material`, `synthwave-84`.
  - An unknown name falls back to `disco`.
- `autonomy`: `conservative` (a PM and its subagents ask before every command, and the PM asks you rather than answer its work subagent's questions itself), `balanced` (default) or `full`. With `full` the orchestrator approves plans without asking, and a PM that died (`gone`) is resumed once without asking (`oke revive <name> --auto`); you are told in one line. If it dies again before it reported anything, you are asked (resume, hold or cancel). Held jobs are never resumed. `conservative` and `balanced` always ask.
- `lean_launch`: start PMs without your plugins, hooks and MCP servers (`--setting-sources project,local --strict-mcp-config`). Only the herdr hooks, your `PreToolUse` hooks, `permissions.deny` and `env` from your `settings.json` are copied into the agent's `lean-settings.json` (readable only by you; `job archive` deletes it). `permissions.ask` is not copied. This cuts the starting context from about 76k to 40k tokens. A PM also gets only its core tools (`--tools`, about 15k tokens at start), which its subagents share (`oke.py extras` lists the extra tools, MCP servers and plugins there are). Set it to `false` if the agents need all your personal settings.
- `models`: the model of the PM (`pm`) and of its review subagents (`reviewer`). Default `opus`. A work subagent runs on its PM's model, or a cheaper one the PM passes.
- `allowed_models`: the models an assignment's `model:` line may pick; any other falls back to the role's model from `models`. Default `[]` (any). A review subagent always runs on `models.reviewer` (`opus`, `sonnet`, `haiku` or a full model id, used as it is), whatever model the PM passes.
- `effort`: the effort level per role (`pm`): `low`, `medium`, `high`, `xhigh` or `max`. With `lean_launch`, a role left out runs at Claude Code's default effort, not at the `effortLevel` of your own settings; without it, PMs read your settings.
- `compact_min_percent`: when a PM has written the report for a task, its mod compacts its context, keeping what its next work needs (its waiting mail, and each of its jobs that is still open and not on hold, the one just reported included) and dropping the finished task's details. It does so only when at least this percentage of the context is used. Default `30`. Turning auto-compact off in Claude Code turns this off too.
- `merge_ignore_untracked`: untracked paths in the checkout that never count as a job's change, such as another tool's state folder. Default `[".omc/"]`. Python caches never count either.
- `max_review_rounds`: review rounds per job before the PM asks you. Default `5`.
- `interview_threshold`, `interview_max_rounds`: the interview the orchestrator runs when your request names nothing concrete (`oke job triage` says so). It scores the goal, constraints and success criteria from 0 to 1 and asks one question at a time about the vaguest part, until the ambiguity (`1 - 0.4 goal - 0.3 constraints - 0.3 criteria`) is at or below the threshold. It also stops when you pick "plan now" or it reaches the round limit.

After installing, follow the checks in `docs/work-checklist.md`.

## Token use

Each agent's mod adds one line per turn (its subagents' turns included) to `usage.csv` in the agent's folder: time, model, input, output, cache read and cache write tokens. A PM's subagent that works for one of its open jobs (planner, researcher, work and review subagents) writes into the job's folder instead, which the job's archive keeps. The orchestrator writes `$OKE_HOME/usage.csv`. `python oke/bin/oke.py cost [job]` adds them up per job (archived jobs too), per PM and for the orchestrator.

## Development

```
cd oke/bin && python -m unittest discover -p "test_*.py"   # CLI and runtime tests
claude plugin test oke                                     # mod (band, board, git guard) tests
```
