# -*- coding: utf-8 -*-
"""1b: does the session open the right page? Model metric (one `claude -p --tools ""` per arm and prompt, through
learn.run_model) and the lexical reference (no model)."""
import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor

import arms
import baseline_bm25
import common
import corpus
import metrics
import targets

HANGUL = re.compile(u"[가-힣]")
ASK = ('Before working, which wiki pages would you open? Answer JSON {"open": ["pages/<name>.md", ...]}, '
       'at most 2, or {"open": []} if none is needed.')
NEG_SPLIT = lambda i: "dev" if i % 2 == 0 else "test"  # noqa: E731


def build_queries():
    """The frozen query list of cases/pick.json from targets.py. Split by target: even index = dev, odd = test."""
    rows = []
    all_targets = [("page", p[0], p[3:]) for p in targets.PAGES] + [("memory", m[0], m[2:]) for m in targets.MEMORY]
    for i, (kind, ident, (en, mixed, pure)) in enumerate(all_targets):
        need = "pages/" + ident if kind == "page" else "memory.md#" + ident
        split = "dev" if i % 2 == 0 else "test"
        for lang, q in (("en", en), ("ko_mixed", mixed), ("ko_pure", pure)):
            rows.append({"id": "%s-%s" % (ident.replace(".md", ""), lang), "lang": lang, "need": need, "q": q, "split": split})
    for i, q in enumerate(targets.NEGATIVES):
        rows.append({"id": "neg-%02d" % i, "lang": "ko_pure" if HANGUL.search(q) else "en", "need": None, "q": q, "split": NEG_SPLIT(i)})
    return rows


def load_queries(path=None):
    return common.read_json(path or os.path.join(common.CASES, "pick.json"))["queries"]


def select(queries, split="test", positives=60, negatives=20):
    pos = [q for q in queries if q["need"] and split in (q["split"], "all")]
    neg = [q for q in queries if not q["need"] and split in (q["split"], "all")]
    return pos[:positives] + neg[:negatives]


def normalize_open(value):
    """The model's `open` list as rel paths `pages/<name>.md` (an absolute path or a bare name is accepted)."""
    out = []
    for v in (value if isinstance(value, list) else [])[:2]:
        m = re.search(r"([a-z0-9][a-z0-9-]*\.md)\s*$", str(v).replace("\\", "/"))
        if m and m.group(1) not in ("memory.md", "user.md", "index.md", "soul.md"):
            out.append("pages/" + m.group(1))
    return out


def prompt_for(arm, query):
    text = "%s\n\n## The user's message\n\n%s\n" % (arm.snapshot, query)
    if arm.inject:
        hits = arm.inject(query)
        if hits:
            text += "\nOKe found these lines that may fit:\n%s\n" % hits
    return text + "\n" + ASK


def setup_wiki(P, root, model, large=False, lines=None, stress=False):
    home = os.path.join(root, "pickhome")
    P.use(home, {"learn": {"model": model}})
    oke = P.oke
    with oke.locked():
        state = oke.load_state()
        P.learn.create_pm(oke, state, {"name": "shop", "about": "the shop service: its tests, builds and releases"})
    folder, shared = oke.wiki_dir("shop"), oke.shared_wiki()
    corpus.build(folder, shared, large=large, lines=lines, rebuild_index=P.wiki.rebuild_index, stress=stress)
    return home, folder, shared


def cache_settings(P):
    """claude -p settings are written by learn.learner_settings on every call: write once, so threads do not race."""
    orig, box, lock = P.learn.learner_settings, {}, threading.Lock()
    def cached(oke):
        with lock:
            if "path" not in box:
                box["path"] = orig(oke)
            return box["path"]
    P.learn.learner_settings = cached
    return lambda: setattr(P.learn, "learner_settings", orig)


def run_arm(P, arm, queries, ledger, home, workers=4, repeat=1, dry=False):
    """[{"id", "lang", "need", "split", "open", "error"}] for the arm; calls stop at the budget."""
    jobs = [(q, r) for q in queries for r in range(repeat)]
    lock = threading.Lock()
    def one(job):
        q, r = job
        row = {"id": q["id"], "lang": q["lang"], "need": q["need"], "split": q["split"], "rep": r, "open": None, "error": None}
        prompt = prompt_for(arm, q["q"])
        row["prompt_chars"] = len(prompt)
        if dry:
            return row
        with lock:
            if ledger.exhausted():
                row["error"] = "budget"
                return row
        try:
            answer = P.learn.run_model(P.oke, prompt, "pick-" + q["id"])
            row["open"] = normalize_open(answer.get("open"))
        except RuntimeError as e:
            row["error"] = str(e)[:200]
        with lock:
            ledger.settle(home)
        return row
    if dry or workers <= 1:
        return [one(j) for j in jobs]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(one, jobs))


def lexical_rows(queries, folder):
    """BM25 reference rows for `queries` against the wiki in `folder`."""
    bm = baseline_bm25.BM25().fit(arms.wiki_docs(folder))
    return [{"id": q["id"], "lang": q["lang"], "need": q["need"], "split": q["split"], "top": bm.rank(q["q"], 3)} for q in queries]


def lexical_report(queries, folder):
    rows = lexical_rows(queries, folder)
    dev, test = [r for r in rows if r["split"] == "dev"], [r for r in rows if r["split"] == "test"]
    threshold = metrics.tune_threshold(dev)
    out = {"scorer": "baseline_bm25 (whitespace tokens, k1 1.2, b 0.75)", "threshold_tuned_on_dev": threshold}
    for name, subset in (("dev", dev), ("test", test), ("all", rows)):
        out[name] = {"no_threshold": metrics.score_lexical(subset), "with_threshold": metrics.score_lexical(subset, threshold)}
    return out
