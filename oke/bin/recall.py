# -*- coding: utf-8 -*-
"""Internal ranking of wiki lines. Nothing here is wired into a hook: learn.build_prompt ranks neighbour
lines for the extractor with it. Another backend (embeddings, say) can replace Lexical through SCORERS."""
import collections
import math
import re
import unicodedata

Doc = collections.namedtuple("Doc", "key rel text keys context")

K1, B = 1.2, 0.75
W_LINE, W_KEYS, W_CONTEXT = 1.0, 1.0, 0.3
CONF_HALF = 6.0  # a BM25 score of this size reads as confidence 0.5

STOP = frozenset((
    "a an the and or but if then else for of to in on at by with from into as is are was were be been being do "
    "does did done it its this that these those i you he she we they my your our their me us them not no yes so "
    "can could will would should may might must have has had having just also than too very there here what "
    "which who when where why how about before after again any all each some such only own same up out over "
    "under more most other another please use used using get got let make").split())
# Korean pieces that carry no topic: request endings and the commonest particles
HANGUL_STOP = frozenset(u"해줘 해주 주세 세요 니다 습니 합니 입니 에서 으로 에게 한테 까지 부터 하는 하고 하면 해서 "
                        u"하기 되는 있는 있습 없는 해야 하세 이다 였다 한다 된다 해라 해봐 줘요 어요 아요 에는 에도 "
                        u"으며 하여 한다 보다 때는 에서는".split())
_HANGUL = re.compile(u"[가-힣]+")
_CHUNK = re.compile(u"[^\\s,;()\\[\\]{}\"'`<>|!?]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def _ident(word, out):
    """An identifier: whole, plus the parts of snake_case, kebab-case, dotted and camelCase."""
    w = word.strip(".-_:")
    if not w:
        return
    if len(w) > 1 and w.lower() not in STOP:
        out.append(w.lower())
    parts = [p for p in re.split(r"[_.\-:]+", w) if p]
    pieces = []
    for p in parts:
        pieces.extend(x for x in _CAMEL.split(p) if x)
    if len(pieces) > 1 or (pieces and pieces[0].lower() != w.lower()):
        for p in pieces:
            p = p.lower()
            if len(p) > 1 and p not in STOP and p != w.lower():
                out.append(p)


def _hangul(run, out):
    if len(run) == 1:
        out.append(run)
        return
    for i in range(len(run) - 1):
        piece = run[i:i + 2]
        if piece not in HANGUL_STOP:
            out.append(piece)


def tokens(text):
    """The terms of a text, in order, with repeats (NFKC, lower case)."""
    out = []
    for chunk in _CHUNK.findall(unicodedata.normalize("NFKC", text or "")):
        chunk = chunk.rstrip(".,:;")
        if not chunk:
            continue
        if "=" in chunk and not chunk.startswith("="):  # KEY=value
            key, _, value = chunk.partition("=")
            _ident(key.lstrip("-"), out)
            chunk = value
        if "/" in chunk or "\\" in chunk:  # a path: whole, parts, basename, stem
            norm = chunk.replace("\\", "/").strip("/")
            if norm:
                out.append(norm.lower())
                names = [p for p in norm.split("/") if p]
                for part in names:
                    _ident(part, out)
                if names:
                    stem = names[-1].rsplit(".", 1)[0]
                    if stem and stem != names[-1]:
                        _ident(stem, out)
            continue
        if chunk.startswith("--") and len(chunk) > 2:  # --flag
            out.append(chunk.lower())
        pos = 0
        for m in _HANGUL.finditer(chunk):
            _word(chunk[pos:m.start()], out)
            _hangul(m.group(0), out)
            pos = m.end()
        _word(chunk[pos:], out)
    return out


def _word(piece, out):
    for w in re.findall(r"[0-9A-Za-z_.\-:]+", piece):
        _ident(w.lstrip("-"), out)


class Scorer(object):
    """Internal ranking of wiki lines; another backend (e.g. embeddings) can replace Lexical later."""

    def fit(self, docs):
        raise NotImplementedError

    def rank(self, query, k):
        """[(doc_index, confidence in [0,1])], best first, at most k."""
        raise NotImplementedError


class Lexical(Scorer):
    """BM25 over the line (1.0), its page's keys (1.0) and the page name and when: text (0.3)."""

    def fit(self, docs):
        self.n = len(docs)
        self.tf = []
        self.df = collections.Counter()
        for d in docs:
            c = collections.Counter()
            for text, w in ((d.text, W_LINE), (d.keys, W_KEYS), (d.context, W_CONTEXT)):
                for t in tokens(text):
                    c[t] += w
            self.tf.append(c)
            self.df.update(c.keys())
        self.avg = (sum(sum(c.values()) for c in self.tf) / float(self.n)) if self.n else 1.0
        self.lens = [sum(c.values()) for c in self.tf]
        return self

    def rank(self, query, k):
        q = collections.Counter(tokens(query))
        scored = []
        for i, c in enumerate(self.tf):
            s = 0.0
            norm = K1 * (1 - B + B * self.lens[i] / (self.avg or 1.0))
            for t in q:
                f = c.get(t)
                if f:
                    idf = math.log(1 + (self.n - self.df[t] + 0.5) / (self.df[t] + 0.5))
                    s += idf * f * (K1 + 1) / (f + norm)
            if s > 0:
                scored.append((i, s))
        scored.sort(key=lambda p: (-p[1], p[0]))
        return [(i, s / (s + CONF_HALF)) for i, s in scored[:k]]


SCORERS = {"lexical": Lexical}


def make(name="lexical"):
    return SCORERS[name]()
