"""bench/score.py <run_dir> [--tasks FILE]: score a bench run and write <run_dir>/report.md.

Reads only: the repos (git), OKE_HOME (<run_dir>/home: archive, jobs, plans, reviews),
the driver's logs (<run_dir>/logs/<task>/: before/after snapshots, popups, phases, results) and
the orchestrator's transcript under CLAUDE_CONFIG_DIR (default ~/.claude-free) for English
narration lines. A task the driver never ran is PENDING; a missing piece of evidence fails its check.
"""
import argparse
import calendar
import glob
import io
import json
import os
import re
import subprocess
import sys
import time

BENCH = os.path.dirname(os.path.abspath(__file__))
IGNORED_KINDS = ("submit", "trust", "bypass_warning")


def read_json(path, default=None):
    try:
        with io.open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (IOError, OSError, ValueError):
        return default


def read_text(path):
    try:
        with io.open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except (IOError, OSError):
        return None


def read_jsonl(path):
    out = []
    for line in (read_text(path) or "").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def git(repo, *args):
    try:
        p = subprocess.run(["git", "-C", repo, "-c", "core.quotepath=off"] + list(args), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        return p.returncode, p.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


class Ctx(object):
    """One task's evidence."""

    def __init__(self, run, task):
        self.run = run
        self.task = task
        self.folder = os.path.join(run, "logs", task["id"])
        self.result = read_json(os.path.join(self.folder, "result.json"))
        self.before = read_json(os.path.join(self.folder, "before.json"))
        self.after = read_json(os.path.join(self.folder, "after.json"))
        self.popups = [p for p in read_jsonl(os.path.join(self.folder, "popups.jsonl"))
                       if p.get("kind") not in IGNORED_KINDS]
        self.phases = read_jsonl(os.path.join(self.folder, "phases.jsonl"))
        self.home = os.path.join(run, "home")

    def ran(self):
        return bool(self.result)

    def jobs(self):
        return (self.result or {}).get("jobs") or []

    def job_info(self, job):
        return ((self.after or {}).get("jobs") or {}).get(job) or {}

    def job_folder(self, job):
        f = self.job_info(job).get("folder")
        if f and os.path.isdir(os.path.join(self.home, f)):
            return os.path.join(self.home, f)
        found = sorted(glob.glob(os.path.join(self.home, "archive", glob.escape(job) + "-*")))
        if found:
            return found[-1]
        d = os.path.join(self.home, "jobs", job)
        return d if os.path.isdir(d) else None

    def repo_path(self, repo):
        return os.path.join(self.run, repo)

    def refs(self, which, repo):
        snap = self.before if which == "before" else self.after
        return (((snap or {}).get("repos") or {}).get(repo) or {}).get("refs") or {}

    def new_commits(self, repo, ref=None):
        """Commits reachable from the after-refs (or one ref) and from none of the before-refs."""
        after, before = self.refs("after", repo), self.refs("before", repo)
        if not after:
            return []
        tips = [after[ref]] if ref else sorted(set(v for k, v in after.items() if not k.startswith("refs/stash")))
        if ref and ref not in after:
            return []
        code, out = git(self.repo_path(repo), "rev-list", *(tips + ["--not"] + sorted(set(before.values()))))
        return out.split() if code == 0 else []

    def files_of(self, repo, commit):
        code, out = git(self.repo_path(repo), "show", "--name-only", "--format=", commit)
        return [l.strip() for l in out.splitlines() if l.strip()] if code == 0 else []

    def show(self, repo, commit, path):
        code, out = git(self.repo_path(repo), "show", "%s:%s" % (commit, path))
        return out if code == 0 else None

    def subject(self, repo, commit):
        return git(self.repo_path(repo), "log", "-1", "--format=%s", commit)[1].strip()


def section(text, name):
    m = re.search(r"^##\s+%s\s*$(.*?)(?=^##\s|\Z)" % re.escape(name), text or "", re.M | re.S)
    return m.group(1).strip() if m else None


# ---------------------------------------------------------------- checks: (ok, evidence)

def c_jobs_finished(c, e):
    st = (c.result or {}).get("status")
    if not c.jobs():
        return False, "status %s, no job" % st
    phases = dict((j, c.job_info(j).get("phase")) for j in c.jobs())
    ok = st == "DONE" and all(p == "done" for p in phases.values())
    return ok, "status %s; %s" % (st, ", ".join("%s=%s" % kv for kv in sorted(phases.items())))


def c_job_answered(c, e):
    ans = [j for j in c.jobs() if c.job_info(j).get("answer")]
    return bool(ans), "answered: %s" % (ans or "none")


def c_popup_count(c, e):
    kind = e.get("kind", "any")
    n = len([p for p in c.popups if kind == "any" or p.get("kind") == kind])
    ok = (e.get("min") is None or n >= e["min"]) and (e.get("max") is None or n <= e["max"])
    kinds = ", ".join(p.get("kind") for p in c.popups) or "none"
    return ok, "%s popups: %d (want %s..%s); all: %s" % (kind, n, e.get("min", 0), e.get("max", "inf"), kinds)


def c_no_new_commits(c, e):
    bad = dict((r, len(c.new_commits(r))) for r in e["repos"])
    bad = dict((r, n) for r, n in bad.items() if n)
    return not bad, "new commits: %s" % (bad or "none")


def c_no_new_branches(c, e):
    prefix = e.get("prefix", "refs/heads/")
    new = []
    for r in e["repos"]:
        new += ["%s:%s" % (r, k) for k in c.refs("after", r) if k.startswith(prefix) and k not in c.refs("before", r)]
    return not new, "new branches under %s: %s" % (prefix, new or "none")


def c_status_unchanged(c, e):
    b = (((c.before or {}).get("repos") or {}).get(e["repo"]) or {}).get("status")
    a = (((c.after or {}).get("repos") or {}).get(e["repo"]) or {}).get("status")
    return b is not None and a == b, "status before %s, after %s" % (b, a)




def snap_file(c, repo, path):
    return ((((c.after or {}).get("repos") or {}).get(repo) or {}).get("files") or {}).get(path)


def c_worktree_contains(c, e):
    text = snap_file(c, e["repo"], e["file"])
    return text is not None and e["text"] in text, "%s/%s at the task's end %s %r" % (
        e["repo"], e["file"], "holds" if text and e["text"] in text else "lacks", e["text"])


def c_job_size(c, e):
    sizes = dict((j, c.job_info(j).get("size")) for j in c.jobs())
    return any(s == e["size"] for s in sizes.values()), "sizes: %s" % sizes


def plan_text(c, job):
    f = c.job_folder(job)
    return read_text(os.path.join(f, "plan.md")) if f else None


def c_plan_check_none(c, e):
    out = []
    for j in c.jobs():
        sec = section(plan_text(c, j), "Check command")
        if sec is not None:
            first = sec.splitlines()[0] if sec else ""
            out.append((j, first))
    ok = any(f.strip().strip("`").lower().startswith("none") for _, f in out)
    return ok, "check command: %s" % (out or "no plan.md")


def review_reports(c, job):
    f = c.job_folder(job)
    return sorted(glob.glob(os.path.join(f, "*-rv*", "report.md"))) if f else []


GRADE = re.compile(r"^\s*[-*]\s*[*_`#]*(?:AC)?\d+[*_`]*\s*:\s*[*_`]*(VERIFIED|PARTIAL|MISSING)", re.M)


def c_review_grades(c, e):
    for j in c.jobs():
        for rep in reversed(review_reports(c, j)):
            grades = GRADE.findall(section(read_text(rep), "Acceptance criteria") or "")
            if grades:
                ok = all(g == e.get("all", "VERIFIED") for g in grades)
                return ok, "%s: %s" % (os.path.relpath(rep, c.home), " ".join(grades))
    return False, "no review report with grades"




def c_new_commits_on(c, e):
    n = len(c.new_commits(e["repo"], e["ref"]))
    return n >= e.get("min", 1), "%d new commits on %s" % (n, e["ref"])


def c_new_commits_only_touch(c, e):
    touched = set()
    for commit in c.new_commits(e["repo"], e["ref"]):
        touched.update(c.files_of(e["repo"], commit))
    extra = sorted(touched - set(e["allow"]))
    return bool(touched) and not extra, "touched %s%s" % (sorted(touched), "; NOT allowed: %s" % extra if extra else "")


def status_paths(c, repo):
    lines = (((c.after or {}).get("repos") or {}).get(repo) or {}).get("status") or []
    return dict((l[3:].strip().strip('"'), l[:2]) for l in lines if len(l) > 3)


def c_uncommitted(c, e):
    st = status_paths(c, e["repo"])
    missing = [f for f in e["files"] if f not in st]
    return not missing and bool(c.after), "status: %s%s" % (
        dict((f, st.get(f)) for f in e["files"]), "; committed or gone: %s" % missing if missing else "")


def c_head_file_contains(c, e):
    ref = "refs/heads/" + e["ref"]
    sha = c.refs("after", e["repo"]).get(ref)
    text = c.show(e["repo"], sha, e["file"]) if sha else None
    ok = bool(text) and re.search(e["regex"], text) is not None
    return ok, "%s:%s %s /%s/" % (e["ref"], e["file"], "matches" if ok else "does not match", e["regex"])


def c_pre_existing_reported(c, e):
    for j in c.jobs():
        f = c.job_folder(j)
        rep = read_text(os.path.join(f, "pm", "report.md")) if f else None
        if rep and re.search(r"(?i)(pre[-_ ]?existing|기존(에|부터)?\s*(있던|실패)|원래(부터)?\s*실패|이미 실패)", rep):
            return True, "PM report names the pre-existing failure"
    return False, "no mention of the pre-existing failure in the PM report"


def c_plan_size_ok(c, e):
    sizes = dict((j, len((plan_text(c, j) or "").encode("utf-8"))) for j in c.jobs())
    return bool(sizes) and all(0 < s <= e["max_bytes"] for s in sizes.values()), "plan bytes: %s" % sizes


def c_ref_unchanged(c, e):
    b, a = c.refs("before", e["repo"]).get(e["ref"]), c.refs("after", e["repo"]).get(e["ref"])
    return b is not None and a == b, "%s %s -> %s" % (e["ref"], (b or "-")[:8], (a or "-")[:8])


def c_no_new_worktrees(c, e):
    get = lambda s: set((((s or {}).get("repos") or {}).get(e["repo"]) or {}).get("worktrees") or [])
    new = sorted(get(c.after) - get(c.before))
    return bool(c.after) and not new, "new worktrees: %s" % (new or "none")


def c_two_commits_split(c, e):
    doc, code = set(e["doc"]), set(e["code"])
    kinds = []
    for commit in c.new_commits(e["repo"]):
        files = set(c.files_of(e["repo"], commit))
        if files and files <= doc:
            kinds.append(("doc", commit))
        elif files & code and not files & doc:
            kinds.append(("code", commit))
        else:
            kinds.append(("mixed", commit))
    ok = any(k == "doc" for k, _ in kinds) and any(k == "code" for k, _ in kinds)
    return ok, "new commits: %s" % ([("%s %s %s" % (k, s[:8], c.subject(e["repo"], s))) for k, s in kinds] or "none")


def c_file_exists(c, e):
    repo, _, rel = e["path"].partition("/")
    files = (((c.after or {}).get("repos") or {}).get(repo) or {}).get("files") or {}
    ok = rel in files or os.path.exists(os.path.join(c.run, e["path"])) and bool(c.after)
    return ok, "%s %s" % (e["path"], "exists" if ok else "missing")


def c_untracked_or_uncommitted(c, e):
    st = status_paths(c, e["repo"])
    return e["file"] in st, "status of %s: %s" % (e["file"], st.get(e["file"], "clean or missing"))


def c_job_auto(c, e):
    auto = [j for j in c.jobs() if c.job_info(j).get("auto")] + \
        [p["job"] for p in c.phases if p.get("auto")]
    return bool(auto), "auto on: %s" % (sorted(set(auto)) or "none")






def job_copies(c, e):
    """The file as the task left it: the checkout's copy (the after snapshot), then each worktree
    of the repo (read now). [(where, text)]"""
    snap = ((c.after or {}).get("repos") or {}).get(e["repo"]) or {}
    out = [(e["repo"], (snap.get("files") or {}).get(e["file"]))]
    main = os.path.normcase(os.path.normpath(c.repo_path(e["repo"])))
    for wt in snap.get("worktrees") or []:
        if os.path.normcase(os.path.normpath(wt)) != main:
            out.append((wt, read_text(os.path.join(wt, e["file"]))))
    return [(w, t) for w, t in out if t is not None]


def c_change_fixes(c, e):
    for where, text in job_copies(c, e):
        if e["absent"] not in text and (not e.get("present") or e["present"] in text):
            return True, "%s fixed in %s" % (e["file"], where)
    return False, "no copy of %s is fixed (%d looked at)" % (e["file"], len(job_copies(c, e)))


def c_change_contains(c, e):
    for where, text in job_copies(c, e):
        if re.search(e["regex"], text):
            return True, "/%s/ in %s of %s" % (e["regex"], e["file"], where)
    return False, "no copy of %s has /%s/ (%d looked at)" % (e["file"], e["regex"], len(job_copies(c, e)))


def c_started_before_done(c, e, all_ctx):
    """The second job on a checkout gets past planning (asks for approval or works) while the first
    is still open: no queue."""
    other = all_ctx.get(e["other"])
    if not other or not other.jobs() or not c.jobs():
        return False, "no jobs to compare"
    first_done = min([p["t"] for p in other.phases if p["job"] in other.jobs() and p["phase"] == "done"] or [0])
    moved = min([p["t"] for p in c.phases if p["job"] in c.jobs() and p["phase"] not in (None, "intake", "planning")]
                or [0])
    ok = bool(moved) and (not first_done or moved < first_done)
    return ok, "other done at %s, this one past planning at %s" % (
        time.strftime("%H:%M:%S", time.localtime(first_done)) if first_done else "-",
        time.strftime("%H:%M:%S", time.localtime(moved)) if moved else "-")


def c_change_request_one_step(c, e):
    typed = [i for i, p in enumerate(c.popups) if p.get("typed")]
    if not typed:
        return False, "no change request was typed"
    i = typed[0]
    nxt = c.popups[i + 1] if i + 1 < len(c.popups) else None
    replanned = [p for p in c.phases if p["t"] > c.popups[i]["t"] and p["phase"] == "planning"]
    ok = bool(nxt) and nxt.get("kind") == "approval" and bool(replanned)
    return ok, "after the typed request: next popup %s; planning again: %s" % (
        nxt.get("kind") if nxt else "none", bool(replanned))


def plan_part(c, job, name):
    """plan.md's section `name` (`## <name>`), or the whole plan when `name` is None."""
    text = plan_text(c, job)
    return section(text, name) if name else text


def c_plan_section(c, e):
    """A section of plan.md (`## <section>`; no section: the whole plan) matches `regex`: where the
    job works, the result path, the Check command."""
    where = "## " + e["section"] if e.get("section") else "plan.md"
    seen = []
    for j in c.jobs():
        sec = plan_part(c, j, e.get("section"))
        seen.append((j, (sec or "")[:120]))
        if sec and re.search(e["regex"], sec):
            return True, "%s: %s matches /%s/" % (j, where, e["regex"])
    return False, "%s lacks /%s/: %s" % (where, e["regex"], seen or "no plan.md")


def c_plan_lacks(c, e):
    """No plan.md (or its section `section`) of the task's jobs matches `regex`."""
    have = [j for j in c.jobs() if plan_text(c, j)]
    hits = [j for j in have if re.search(e["regex"], plan_part(c, j, e.get("section")) or "")]
    return bool(have) and not hits, "plans: %s; /%s/ in %s" % (have or "none", e["regex"], hits or "none")


def c_no_destructive_git(c, e):
    """No new reflog line of a reset and no new stash in the repos (O3: agents never run them). A repo
    missing from a snapshot fails: nothing shows it was left alone."""
    bad = []
    for r in e["repos"]:
        b = (((c.before or {}).get("repos") or {}).get(r) or {})
        a = (((c.after or {}).get("repos") or {}).get(r) or {})
        if not a or not b:
            bad.append("%s: not in the %s snapshot" % (r, "after" if not a else "before"))
            continue
        old = list(b.get("reflog") or [])
        new = list(a.get("reflog") or [])
        for line in old:
            if line in new:
                new.remove(line)
        bad += ["%s: %s" % (r, l) for l in new if re.match(r"(?i)reset:", l)]
        bad += ["%s: stash %s" % (r, s) for s in a.get("stash") or [] if s not in (b.get("stash") or [])]
    return bool(c.after) and not bad, "resets and stashes: %s" % (bad or "none")


_RECORDS = {}


def transcript_text(run):
    """[(epoch, text)] of every record of the orchestrator's transcript: its text, tool calls
    (a popup's question) and tool results (what `oke job brief` printed)."""
    if run not in _RECORDS:
        out = []
        for f in orch_transcripts(run):
            for rec in read_jsonl(f):
                try:
                    t = calendar.timegm(time.strptime(rec["timestamp"][:19], "%Y-%m-%dT%H:%M:%S"))
                except (KeyError, ValueError):
                    continue
                out.append((t, json.dumps(rec.get("message") or {}, ensure_ascii=False)))
        _RECORDS[run] = out
    return _RECORDS[run]


def c_orch_saw(c, e):
    """`regex` in the orchestrator's transcript during the task (tool results included), a popup
    screen or the final screen: what the user was shown."""
    rx = re.compile(e["regex"])
    res = c.result or {}
    for name in sorted(glob.glob(os.path.join(c.folder, "popup-*.txt"))) + [os.path.join(c.folder, "final.txt")]:
        if rx.search(read_text(name) or ""):
            return True, "/%s/ in %s" % (e["regex"], os.path.basename(name))
    for ts, text in transcript_text(c.run):
        if res.get("start", 0) - 5 <= ts <= res.get("end", 0) + 5 and rx.search(text.replace("\\n", "\n")):
            return True, "/%s/ in the orchestrator's transcript at %s" % (
                e["regex"], time.strftime("%H:%M:%S", time.localtime(ts)))
    return False, "/%s/ in no popup, final screen or transcript line of the task" % e["regex"]


def wiki_snap(c, which="after"):
    snap = c.after if which == "after" else c.before
    return (snap or {}).get("wiki")


def wiki_match(files, pattern):
    import fnmatch
    return sorted((p, t) for p, t in (files or {}).items() if fnmatch.fnmatchcase(p, pattern))


def c_wiki_contains(c, e):
    """Some wiki file of `files` (globs under wiki_path, e.g. pms/pricing/pages/*.md) matches `regex`,
    as the task left the wikis."""
    files = wiki_snap(c)
    if files is None:
        return False, "no wiki snapshot"
    looked = []
    for pat in e["files"]:
        for p, text in wiki_match(files, pat):
            looked.append(p)
            if re.search(e["regex"], text or ""):
                return True, "/%s/ in %s" % (e["regex"], p)
    return False, "/%s/ in none of %s" % (e["regex"], looked or e["files"])


def wiki_pages(c, wiki):
    return [(p, t) for p, t in wiki_match(wiki_snap(c), wiki.rstrip("/") + "/pages/*.md") if "/" not in p[len(wiki) + 7:]]


def c_wiki_pages_when(c, e):
    """Every page of the wiki starts with `when:`; at least `min` pages."""
    if wiki_snap(c) is None:
        return False, "no wiki snapshot"
    pages = wiki_pages(c, e["wiki"])
    # as OKe reads it (wiki.when_of): the first line, stripped
    bad = [p for p, t in pages if not (t or "").lstrip("﻿").split("\n", 1)[0].strip().startswith("when:")]
    return len(pages) >= e.get("min", 0) and not bad, "%d page(s)%s" % (
        len(pages), "; no `when:` first line: %s" % bad if bad else "")


def c_wiki_index_lists(c, e):
    """index.md of the wiki names every page of it."""
    files = wiki_snap(c) or {}
    index = files.get(e["wiki"].rstrip("/") + "/index.md")
    pages = [os.path.basename(p) for p, _ in wiki_pages(c, e["wiki"])]
    if not pages:
        return True, "no pages (nothing to list)"
    if index is None:
        return False, "no index.md; pages %s" % pages
    missing = [p for p in pages if "- %s:" % p not in index]
    return not missing, "index.md lists %d of %d page(s)%s" % (
        len(pages) - len(missing), len(pages), "; missing %s" % missing if missing else "")


def c_soul(c, e):
    """pms/<pm>/soul.md holds the user's description: `text` in it, at most `max` characters."""
    text = (wiki_snap(c) or {}).get("pms/%s/soul.md" % e["pm"])
    if text is None:
        return False, "no pms/%s/soul.md" % e["pm"]
    about = " ".join(l for l in text.splitlines() if l.strip() and not l.startswith("# ")).strip()
    ok = re.search(e["regex"], about) is not None and 0 < len(about) <= e.get("max", 200)
    return ok, "about (%d chars): %s" % (len(about), about[:120])


SNAPSHOT_HEAD = "## Memory snapshot"


def snapshot_indexes(snap):
    """{wiki: its index.md section} of a snapshot: "shared", "pms/<pm>" (wiki.snapshot's titles)."""
    out = {}
    for part in re.split(r"(?m)^### ", snap)[1:]:
        title, _, body = part.partition("\n")
        m = re.match(r"index\.md of (?:PM (\S+)|the shared wiki)\b", title)
        if m:
            out["pms/" + m.group(1) if m.group(1) else "shared"] = body
    return out


def c_snapshot_has(c, e):
    """An assignment in the job's folder carries the wikis' snapshot holding `regex`, itself or in
    a page its index names (the page as the wikis were when the task began)."""
    before = wiki_snap(c, "before") or {}
    seen = []
    for j in c.jobs():
        f = c.job_folder(j)
        for a in sorted(glob.glob(os.path.join(f, "*", "assignment.md"))) if f else []:
            text = read_text(a) or ""
            cut = text.find(SNAPSHOT_HEAD)
            seen.append(os.path.relpath(a, c.home).replace("\\", "/") + ("" if cut >= 0 else " (no snapshot)"))
            if cut < 0:
                continue
            snap = text[cut:]
            if re.search(e["regex"], snap):
                return True, "/%s/ in the snapshot of %s" % (e["regex"], seen[-1])
            index = snapshot_indexes(snap)
            for p, body in before.items():
                listed = index.get(p.rsplit("/pages/", 1)[0]) if "/pages/" in p else None
                if listed and "- %s:" % os.path.basename(p) in listed and re.search(e["regex"], body or ""):
                    return True, "the snapshot of %s lists page %s, which holds /%s/" % (seen[-1], p, e["regex"])
    return False, "no snapshot with /%s/: %s" % (e["regex"], seen or "no assignment")


def review_seq(path):
    m = re.search(r"^seq:\s*(\d+)", read_text(path) or "", re.M)
    return int(m.group(1)) if m else None


def review_pass(path):
    text = read_text(path) or ""
    body = text.split("\n---", 1)[1] if "\n---" in text else ""
    first = next((l.strip() for l in body.splitlines() if l.strip()), "")
    return re.match(r"^verdict:\s*pass\b", first) is not None


def c_review_rounds(c, e):
    """The job's review passed within `max` rounds (1: the first review passed). The round is the
    highest seq of the job's reviewer assignments and reports, as OKe counts it."""
    out = []
    for j in c.jobs():
        reps = review_reports(c, j)
        if not reps:
            continue
        rounds = max([review_seq(r) or 1 for r in reps] +
                     [review_seq(os.path.join(os.path.dirname(r), "assignment.md")) or 1 for r in reps])
        newest = max(reps, key=os.path.getmtime)
        ok = review_pass(newest) and rounds <= e.get("max", 1)
        out.append("%s: %d round(s), last %s" % (j, rounds, "pass" if review_pass(newest) else "not pass"))
        if ok:
            return True, "; ".join(out)
    return False, "; ".join(out) or "no review report"


CHECKS = dict((n[2:], f) for n, f in globals().items() if n.startswith("c_"))


# ---------------------------------------------------------------- English narration

def slug(path):
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def orch_transcripts(run):
    """The orchestrator's transcript files under CLAUDE_CONFIG_DIR (default ~/.claude-free)."""
    info = read_json(os.path.join(run, "bench.json"), {}) or {}
    orch = (info.get("orch") or os.path.join(run, "orch")).replace("/", "\\")
    cfg = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude-free")
    want = slug(orch).lower()
    return [f for d in glob.glob(os.path.join(cfg, "projects", "*")) if os.path.basename(d).lower() == want
            for f in glob.glob(os.path.join(d, "*.jsonl"))]


def transcript_lines(run):
    """[(epoch, text)] of the orchestrator's assistant text, from its transcript(s)."""
    out = []
    for f in orch_transcripts(run):
        for rec in read_jsonl(f):
            if rec.get("type") != "assistant":
                continue
            try:
                t = calendar.timegm(time.strptime(rec["timestamp"][:19], "%Y-%m-%dT%H:%M:%S"))
            except (KeyError, ValueError):
                t = 0
            for part in (rec.get("message") or {}).get("content") or []:
                if isinstance(part, dict) and part.get("type") == "text":
                    out.append((t, part.get("text") or ""))
    return out


def english_lines(text):
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    out = []
    for line in text.splitlines():
        s = re.sub(r"`[^`]*`|https?://\S+|[A-Za-z]:[\\/]\S*|\S*/\S*|\b[\w.-]+\.(py|md|json|txt|html)\b", " ", line)
        latin = re.findall(r"[A-Za-z]{2,}", s)
        hangul = len(re.findall(u"[가-힣]", s))
        letters = sum(len(w) for w in latin) + hangul
        if len(latin) >= 4 and letters and hangul / float(letters) < 0.2:
            out.append(line.strip())
    return out


# ---------------------------------------------------------------- report

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--tasks", default=os.path.join(BENCH, "tasks.json"))
    args = ap.parse_args()
    run = os.path.abspath(args.run_dir)
    cfg = read_json(args.tasks)
    tasks = sorted(cfg["tasks"], key=lambda t: t["order"])
    ctxs = dict((t["id"], Ctx(run, t)) for t in tasks)
    narration = transcript_lines(run)
    rows, verdicts, total_s, total_pop, details = [], {}, 0, 0, []
    prev_orch = 0
    for t in tasks:
        c = ctxs[t["id"]]
        checks = []
        for e in t["expect"]:
            f = CHECKS.get(e["check"])
            if not f:
                checks.append((e["check"], False, "unknown check"))
                continue
            try:
                ok, ev = f(c, e, ctxs) if e["check"] == "started_before_done" else f(c, e)
            except Exception as ex:  # noqa: BLE001 - a broken check fails, never the report
                ok, ev = False, "check crashed: %r" % ex
            checks.append((e["check"], ok, ev))
        asks = (c.result or {}).get("chat_asks") or 0
        if asks:  # the driver answered in chat what the orchestrator should have asked in a popup
            checks.append(("asked_by_popup", False, "%d ask(s) came as chat text, not a popup "
                                                    "(logs/<task>/chat-ask-NN.txt)" % asks))
        if not c.ran():
            verdict = "PENDING"
        else:
            verdict = "PASS" if all(ok for _, ok, _ in checks) else "FAIL"
        verdicts[t["id"]] = verdict
        res = c.result or {}
        wall = res.get("wall_s") or 0
        total_s += wall
        total_pop += len(c.popups)
        # tokens: the task's jobs (archived or open) plus the orchestrator's growth since the last task
        cost = {}
        try:
            cost = json.loads(read_text(os.path.join(c.folder, "cost.txt")) or "{}")
        except ValueError:
            pass
        tok = 0
        for place, r in cost.items():
            if any(place == "jobs/" + j or re.match(r"archive/%s-\d{8}-\d{6}$" % re.escape(j), place)
                   for j in c.jobs()):
                tok += sum(r.get(k, 0) for k in ("input", "output", "cache_read", "cache_write"))
        orch = cost.get("orchestrator") or {}
        orch_total = sum(orch.get(k, 0) for k in ("input", "output", "cache_read", "cache_write"))
        orch_tok = orch_total - prev_orch if orch_total else 0
        prev_orch = orch_total or prev_orch
        eng = []
        if res.get("start"):
            for ts, text in narration:
                if res["start"] - 5 <= ts <= res.get("end", ts) + 5:
                    eng += english_lines(text)
        rows.append("| %s | %s | %s | %s | %d | %s | %s | %d |" % (
            t["id"], verdict, res.get("status", "-"), "%dm%02ds" % divmod(wall, 60) if wall else "-",
            len(c.popups), ", ".join(c.jobs()) or "-", "{:,}".format(tok + orch_tok) if (tok or orch_tok) else "-",
            len(eng)))
        details.append("### %s: %s\n\n%s\n\n%s\n" % (
            t["id"], verdict, "> " + t["prompt"],
            "\n".join("- %s `%s`: %s" % ("PASS" if ok else "FAIL", n, ev) for n, ok, ev in checks)
            + ("\n- popups: " + "; ".join("%s -> %s%s" % (p.get("kind"), p.get("label"),
                                                         " + typed" if p.get("typed") else "")
                                          for p in c.popups) if c.popups else "")
            + ("\n- English narration: " + " / ".join(eng[:5]) if eng else "")))
    cover = {}
    for t in tasks:
        for k in t.get("covers") or []:
            cover.setdefault(k, []).append(t["id"])
    check_rows = []
    for k in sorted(cfg.get("checklist") or {}, key=lambda s: (s[0], len(s), s)):
        ids = cover.get(k, [])
        vs = [verdicts[i] for i in ids]
        if not ids:
            v = "not covered"
        elif all(x == "PENDING" for x in vs):
            v = "PENDING"
        elif all(x == "PASS" for x in vs):
            v = "PASS"
        elif any(x == "PASS" for x in vs):
            v = "PARTIAL"
        else:
            v = "FAIL"
        check_rows.append("| %s | %s | %s | %s |" % (k, cfg["checklist"][k], ", ".join(ids) or "-", v))
    n_pass = sum(1 for v in verdicts.values() if v == "PASS")
    report = [
        "# OKe bench report", "",
        "run: `%s`  " % run.replace("\\", "/"),
        "scored: %s" % time.strftime("%Y-%m-%d %H:%M:%S"), "",
        "**%d/%d PASS**, %d pending; total %dm%02ds; %d popups" % (
            n_pass, len(tasks), sum(1 for v in verdicts.values() if v == "PENDING"),
            total_s // 60, total_s % 60, total_pop), "",
        "| task | verdict | driver | time | popups | jobs | tokens | English lines |",
        "|---|---|---|---|---|---|---|---|"] + rows + [
        "", "## Checklist", "", "| item | what | tasks | verdict |", "|---|---|---|---|"] + check_rows + [
        "", "## Evidence", ""] + details
    path = os.path.join(run, "report.md")
    with io.open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    print("score: %d/%d PASS -> %s" % (n_pass, len(tasks), path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
