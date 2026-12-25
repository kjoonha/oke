# OKe: a first run that shows what OKe does, and a guard that keeps its promise

Date: 2026-12-25. Status: draft, for the user's approval. The user asked for this design after an audit. Every call in
it is a proposal *(mine)* until then.

## Why

The goal is an OKe many people love. Two things stand in the way first:

- **The first run hides the point.** OKe is "one of them answers the others for you", but both switches start off and
  nobody says so. `oke start` prints `started <name> in <folder>`, and the skill never has the orchestrator offer a
  switch. Without herdr the session has no tab either, so a new user can see nothing happen.
- **"Risky calls stay yours" is partly the model's word.** The README says anything sent out "always comes to you". The
  guard lets `terraform destroy -auto-approve`, `kubectl delete ns x`, `vercel --prod`, `curl -F f=@.env ...`, `scp`,
  `npx npm publish` and every MCP tool through to the orchestrator (run against `guard.reason`, 2026-12-25).

They ship together: OKe should offer auto-answer only once the guard behind it is stronger.

**Goals.** A new user sees the orchestrator answer a session in their first sitting. What the README promises is what
the code does, and what the code cannot do is said beside the promise.

**Not in this.** Notifications, a morning summary, a demo recording, the GitHub description, refactoring.

**Would make it a failure.** Auto-answer turned on without the user's yes. So many dialogs handed back that people
switch auto-answer off or move to `bypassPermissions`.

## 1. The guard

### Approaches

- (a) **Add the missing commands to the list.** Quiet, but an MCP tool nobody listed still gets through.
- (b) **Only known-safe commands go to the orchestrator.** Strongest, but every project's own scripts would come to the
  user, and auto-answer would be worth little.
- (c) **(a) for shell commands, (b) for MCP tools, and a list the user can allow.** *Proposed.* A shell command is
  mostly local work. An MCP tool mostly acts on an outside service, and its name does not reliably say whether it
  writes.

### What becomes the user's

| Reason | New |
|---|---|
| it cannot be undone | `terraform`/`tofu destroy`, or `apply` with `-destroy`; `pulumi destroy`; `kubectl delete`; `helm uninstall`; `docker` `system`/`volume` `prune` and `volume rm`; `aws s3 rm`/`rb`; `mkfs*`; `dd` with `of=/dev/...` other than `/dev/null`; `DROP` or `TRUNCATE` in the text given to `psql`, `mysql`, `mariadb` or `sqlite3` |
| it sends something out | deploys: `terraform`/`tofu apply`, `pulumi up`, `kubectl apply`/`create`/`replace`/`patch`/`scale`/`rollout`, `helm install`/`upgrade`, `vercel` and `netlify deploy`, `wrangler deploy`/`publish`, `fly`/`flyctl deploy`, `firebase deploy`, `gcloud ... deploy`; `aws s3 cp`/`sync`/`mv` |
| | a script or target whose name has the word `deploy`, `publish` or `release`: `npm run deploy`, `make release`, `pnpm deploy:prod` |
| | uploads and remote shells: `curl` with data, a file, or a method other than GET or HEAD; `wget --post-*`; `ssh`; `scp`, `sftp`, and `rsync` with a remote side |
| | `glab` and `tea` writes, as for `gh` |
| | **every MCP tool** (`mcp__*`) |
| it runs code from the web | *(new reason)* `curl` or `wget` piped into a shell or an interpreter |
| it installs for the whole computer | `cargo install`, `go install`, `pipx install`, `uv tool install`, `pip install --user` |

- `npx`, `pnpm dlx`, `yarn dlx`, `bunx` and `uvx` are read through to the command they run.
- Requests to `localhost`, `127.0.0.1` and `::1` stay the orchestrator's: trying the app being built is ordinary work.
- With **auto-ship** on, `glab mr create`/`merge` is the handoff, as `gh pr create`/`merge` is.
- `vercel` alone deploys, so it counts; `vercel dev`, `ls`, `logs` and `inspect` do not. `--dry-run` and `--help` never
  count, nor does `terraform plan`.

### What stays the orchestrator's, and is said so

- Shell writes outside the worktree (`cp`, `mv`, `>`): decided on 2026-12-24, not reopened.
- Plain `pip install`: the text does not show whether a virtual environment is active.
- `WebFetch` and `WebSearch`: they read.
- What a script, an alias or a program does inside.

### The user's own list

A new key in `~/.oke/config.json`, empty by default:

```json
{ "orchestrator_may": ["mcp__linear__*", "npm run deploy:preview"] }
```

- An entry that starts with `mcp__` matches a tool's name, with `*` for the rest. Any other entry matches a command that
  begins with those words.
- It lifts **only** "it sends something out". What cannot be undone, reaches outside, installs globally or runs code
  from the web stays the user's.
- In `a && b` each command needs its own match.
- A wrong value is reported as other settings are, and counts as an empty list.
- The skill tells the orchestrator never to edit it. The band and board do not show it.

The hook and `oke answer` both ask `guard.reason`, so both get this from one place.

### What the README says

> 🔒 **Risky calls stay yours.** OKe hands you the permission requests it can recognize as risky: deleting outside the
> worktree, global installs, deploys, uploads, connected tools, anything that can't be undone. It reads the command, not
> what a script does inside, and it sees only what Claude Code asks permission for.

The guide adds that `bypassPermissions`, auto mode and your own allow rules ask for less, so the guard sees less.

## 2. The first run

### Approaches

- (a) **auto-answer on by default.** The quickest demo, but it acts for people who never said yes.
- (b) **Print a hint about the switches.** Cheap, and easy to miss.
- (c) **The orchestrator asks once, after the first start.** *Proposed.* One question, at the moment it makes sense.

### What the user sees

```
Started login-fix on branch oke/login-fix.
Open it any time: claude attach login-fix

It will stop to ask things: which approach, whether the plan is fine. Shall I answer those for you?
  1. Yes, for login-fix
  2. Yes, for every new session too
  3. No, I'll answer myself
Risky requests I can recognize still come to you, and so does the merge.
```

- 1 turns auto-answer on for that session. 2 does that and makes it the default. 3 changes nothing.
- auto-ship is not offered; the last line says the merge stays theirs.
- The session starts working at once and does not wait for the answer. A popup already on its screen stays the user's.
- When several sessions start from one request, it asks once, for all of them.
- It asks once per computer. It never asks when a switch was given with the start, when a default is on, or when any
  session has a switch on. Someone who upgrades with everything off is asked once.

### How

- `oke start` prints how to open the session, for every runtime.
- When the question is due, it also prints one line telling the orchestrator to ask, and notes in `work.json` that it
  did (`offered`). Code decides **when**, the skill says **how**, so `/clear` cannot make it ask twice.
- The note is written with the start's final save: a start that fails does not use the question up.
- `--after` does not trigger it: nothing runs yet. The later `--now` can.

### `/oke:doctor`

`oke doctor` checks the setup and changes nothing. One line per check, with the fix under what is wrong:

```
ok    Claude Code 2.1.358 (2.1.348 or later)
ok    Python 3.12, git 2.43
FAIL  superpowers is not installed
      claude plugin install superpowers@claude-plugins-official
ok    ~/.oke can be written, config.json is fine
note  no herdr: sessions run in the background; open one with claude attach <name>
note  no orchestrator is watching: type /oke:orchestrate
```

- It also checks that Claude Code trusts this repository, which a background start needs, and `crossSessionInbound`,
  which adopted sessions need.
- Exit code 1 only on a FAIL. It starts no session and uses no network. The README points to it right after the install.

## Tests

- **Guard:** each command above goes into `test_guard.py` under its reason, and its harmless neighbours into `FINE`:
  `curl https://x`, `curl -d a=b localhost:3000`, `terraform plan`, `kubectl get pods`, `docker compose up`,
  `npm run build`, `vercel dev`. Then wrapped forms (`bash -c`, `&&`, `npx`), and the allowed list, including that it
  does not lift `terraform destroy`.
- **Hook:** an MCP permission is not held; an allowed one is.
- **First run:** the line prints once; not after a failed start, with a switch given, or with one already on.
- **Doctor:** each FAIL and note against the fake `claude`, on all three systems in CI.
- **Live, by hand or with the drill:** a fresh `~/.oke`, one job, the question, answer 1, and the orchestrator answering
  the session's first question. Unit tests cannot show that the orchestrator really asks.

Docs change with it, in English and Korean: README, guide (switches, configuration, troubleshooting), and the skill.

## Risks

- **More dialogs.** People who use MCP tools heavily will notice first. `orchestrator_may` is the way out, and the
  orchestrator's line about a waiting session names the entry that would allow it.
- **The list is never complete.** A new deploy tool gets through until it is added. The README now says so.
- **False alarms.** A local script named `release` goes to the user. One extra look costs less than one wrong release.

## Order

1. The guard and `orchestrator_may`, with the README's new wording.
2. The question after the first start.
3. `/oke:doctor`.

Each can merge alone. The question must not ship before the guard.

## Left to the builder

The parsing inside `guard.py`, exact wording, and doctor's order of checks.
