# -*- coding: utf-8 -*-
"""Internal ranking of wiki lines. Nothing here is wired into a hook: learn.build_prompt ranks neighbour
lines for the extractor with it."""
import collections
import math
import re
import unicodedata

Doc = collections.namedtuple("Doc", "key rel text context")

K1, B = 1.2, 0.75
W_LINE, W_CONTEXT = 1.0, 0.3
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
# Common development words in Korean and the English a wiki written in English uses for them: a query's Korean
# word adds these terms (query side only). General vocabulary, not one project's.
KO_EN = dict((k, v.split()) for k, v in (
    (u"테스트", "test tests testing"), (u"시험", "test testing staging"), (u"검사", "check lint test"),
    (u"배포", "deploy release"), (u"릴리스", "release"), (u"출시", "release"), (u"빌드", "build"),
    (u"설치", "install"), (u"설정", "config settings configure"), (u"환경변수", "env environment variable"),
    (u"환경", "env environment"), (u"변수", "variable var"), (u"커밋", "commit"), (u"브랜치", "branch"),
    (u"갈래", "branch"), (u"병합", "merge"), (u"머지", "merge"), (u"리뷰", "review"), (u"저장소", "repo repository"),
    (u"서버", "server"), (u"로컬", "local"), (u"디비", "db database"), (u"데이터베이스", "db database"),
    (u"테이블", "table schema"), (u"칼럼", "column migration"), (u"컬럼", "column migration"),
    (u"마이그레이션", "migration migrate"), (u"스키마", "schema"), (u"데이터", "data"), (u"가짜", "fake fixture mock"),
    (u"목업", "mock"), (u"로그", "log logging"), (u"기록", "log logging record"), (u"오류", "error"),
    (u"에러", "error"), (u"실패", "error failure fail"), (u"예외", "exception error"), (u"경고", "warning"),
    (u"캐시", "cache caching"), (u"임시", "cache temp ttl"), (u"저장", "store save storage"), (u"검색", "search index"),
    (u"색인", "index"), (u"결제", "payment payments"), (u"금액", "amount money price"), (u"가격", "price pricing"),
    (u"할인", "discount"), (u"세금", "tax"), (u"메일", "email mail"), (u"이메일", "email"), (u"문구", "text copy string"),
    (u"번역", "translation i18n"), (u"언어", "language locale i18n"), (u"화면", "screen ui frontend page"),
    (u"프론트", "frontend"), (u"백엔드", "backend"), (u"앱", "app mobile"), (u"휴대폰", "mobile phone"),
    (u"모바일", "mobile"), (u"사진", "image photo upload"), (u"이미지", "image"), (u"파일", "file files"),
    (u"업로드", "upload"), (u"용량", "size limit"), (u"제한", "limit"), (u"권한", "permission auth"),
    (u"로그인", "login auth session"), (u"인증", "auth authentication token"), (u"토큰", "token"),
    (u"세션", "session"), (u"사용자", "user users"), (u"고객", "customer"), (u"목록", "list pagination"),
    (u"페이지", "page pagination"), (u"실시간", "realtime websocket"), (u"알림", "notification notify alert"),
    (u"작업", "job task work"), (u"백그라운드", "background job worker"), (u"예약", "schedule cron"),
    (u"시간대", "timezone tz"), (u"시간", "time"), (u"날짜", "date"), (u"성능", "performance perf profiling"),
    (u"느린", "slow performance profiling"), (u"느려", "slow performance profiling"), (u"모니터링", "monitoring"),
    (u"그래프", "graph dashboard metrics"), (u"상태", "status health"), (u"문서", "docs documentation"),
    (u"라이브러리", "library dependency package"), (u"의존성", "dependency dependencies"), (u"패키지", "package"),
    (u"버전", "version"), (u"파이썬", "python"), (u"자료형", "type"), (u"경로", "path paths"), (u"규칙", "rule convention"),
    (u"스타일", "style lint format"), (u"포맷", "format"), (u"기능", "feature"), (u"플래그", "flag flags"),
    (u"순서", "order steps"), (u"절차", "steps procedure"), (u"명령", "command"), (u"스크립트", "script"),
    (u"자동", "ci auto automatic"), (u"도커", "docker"), (u"컨테이너", "container docker"), (u"코드", "code"),
    (u"함수", "function"), (u"클래스", "class"), (u"모듈", "module"), (u"의존", "dependency"), (u"보안", "security"),
    (u"비밀번호", "password"), (u"대기열", "queue"), (u"큐", "queue"), (u"재시도", "retry"),
))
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


def expand(text):
    """The English terms (KO_EN) of the Korean words in `text`: a word holds a glossary word (particles and endings
    after it are fine)."""
    out = []
    for run in _HANGUL.findall(unicodedata.normalize("NFKC", text or "")):
        for ko, en in KO_EN.items():
            if ko in run:
                out.extend(en)
    return out


class Lexical(object):
    """BM25 over the line (1.0) and the page name and when: text (0.3)."""

    def fit(self, docs):
        """Index `docs` (Doc tuples); returns self."""
        self.n = len(docs)
        self.tf = []
        self.df = collections.Counter()
        for d in docs:
            c = collections.Counter()
            for text, w in ((d.text, W_LINE), (d.context, W_CONTEXT)):
                for t in tokens(text):
                    c[t] += w
            self.tf.append(c)
            self.df.update(c.keys())
        self.avg = (sum(sum(c.values()) for c in self.tf) / float(self.n)) if self.n else 1.0
        self.lens = [sum(c.values()) for c in self.tf]
        return self

    def rank(self, query, k):
        """[(doc_index, confidence in [0,1])], best first, at most k."""
        q = collections.Counter(tokens(query) + expand(query))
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
