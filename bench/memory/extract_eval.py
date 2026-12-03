# -*- coding: utf-8 -*-
"""1a: the extractor eval. Each case runs the production path: learn.condense -> cap_newest -> build_prompt ->
run_model (claude -p, cost to learn/cost.log) -> apply_entry; the wiki diff is what was kept, the answer what was proposed."""
import copy
import glob
import io
import json
import os

import common
import corpus
import metrics
import transcript


def load_cases(selected=None):
    paths = sorted(glob.glob(os.path.join(common.CASES, "extract", "*.json")))
    cases = []
    for p in paths:
        c = common.read_json(p)
        c["_path"] = p
        if not selected or any(s == c["id"] or os.path.basename(p).startswith(s) for s in selected):
            cases.append(c)
    return cases


def turns_of(case):
    turns = list(case["turns"])
    noise = case.get("noise")
    if noise:
        turns[noise["after"]:noise["after"]] = transcript.noise_turns(noise["seed"], noise["count"])
    return turns + list(case.get("tail") or [])


def setup(P, case, root, model):
    """Temp OKE_HOME, the PM with its wiki, the toy repo and the transcript; returns what a run needs."""
    base = os.path.join(root, case["id"])
    home, repo = os.path.join(base, "home"), os.path.join(base, "repo")
    P.use(home, {"learn": {"model": model}})
    commit = common.init_repo(repo, case["repo"]["files"])
    oke, spec = P.oke, case["pm"]
    with oke.locked():
        state = oke.load_state()
        name = P.learn.create_pm(oke, state, {"name": spec["name"], "about": spec["about"]})
    folder, shared = oke.wiki_dir(name), oke.shared_wiki()
    if spec.get("corpus") == "large":
        corpus.build(folder, shared, large=True)
    mem = os.path.join(folder, "memory.md")
    old = open(mem, encoding="utf-8").read() if os.path.exists(mem) else ""
    common.write_text(mem, old + "".join("- %s\n" % m for m in spec.get("memory") or []))
    for page, text in (spec.get("pages") or {}).items():
        common.write_text(os.path.join(folder, "pages", page), text)
    if case.get("user_md"):
        common.write_text(os.path.join(shared, "user.md"), "".join("- %s\n" % m for m in case["user_md"]))
    P.wiki.rebuild_index(folder)
    path = os.path.join(base, "t.jsonl")
    common.write_text(path, "\n".join(transcript.build(turns_of(case), repo.replace("\\", "/"))) + "\n")
    session = "s-" + case["id"]
    fields = {"agent": True} if case.get("agent") else {}
    P.basic.touch_session(oke, session, pm=name if case.get("bound", True) else None, transcript=path, **fields)
    return {"home": home, "repo": repo, "pm": name, "session": session, "path": path, "commit": commit}


def build(P, ctx):
    """(prompt, condensed text) exactly as extract_locked builds them."""
    rec = P.basic.read_session(P.oke, ctx["session"])
    lines, _ = P.learn.read_new(ctx["path"], 0)
    text = P.learn.cap_newest("\n".join(P.learn.condense(lines)))
    return P.learn.build_prompt(P.oke, rec, text), text


def run_case(P, case, root, model, ledger, dry=False):
    ctx = setup(P, case, root, model)
    prompt, text = build(P, ctx)
    row = {"id": case["id"], "lang": case.get("lang"), "prompt_chars": len(prompt), "condensed_chars": len(text),
           "estimate_usd": common.estimate_cost(model, len(prompt)), "cost_usd": 0.0, "error": None, "items": None}
    if dry:
        return row
    if ledger.exhausted():
        row["error"] = "budget"
        return row
    before = P.learn.snapshot(P.oke, ctx["pm"])
    try:
        answer = P.learn.run_model(P.oke, prompt, ctx["session"])
    except RuntimeError as e:
        row["error"] = str(e)[:300]
        ledger.settle(ctx["home"])
        row["cost_usd"] = round(common.cost_log_total(ctx["home"]), 4)
        row["score"] = metrics.score_extract_case(case, [], before, before)
        return row
    ledger.settle(ctx["home"])
    row["cost_usd"] = round(common.cost_log_total(ctx["home"]), 4)
    raw = copy.deepcopy(answer["items"])
    P.learn.apply_entry(P.oke, {"session": ctx["session"], "pm": answer.get("pm"), "items": answer["items"]})
    after = P.learn.snapshot(P.oke, ctx["pm"])
    row["items"] = raw
    added, removed = metrics.wiki_diff(before, after)
    row["kept"] = {"added": added, "removed": removed}
    row["score"] = metrics.score_extract_case(case, raw, before, after)
    return row


def run(P, cases, root, model, ledger, dry=False):
    rows = []
    for case in cases:
        rows.append(run_case(P, case, root, model, ledger, dry))
    scores = [r["score"] for r in rows if r.get("score")]
    return {"cases": rows, "aggregate": metrics.aggregate_extract(scores) if scores else None,
            "prompt_chars_total": sum(r["prompt_chars"] for r in rows),
            "cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
            "estimate_usd": round(sum(r["estimate_usd"] for r in rows), 4)}
