#!/usr/bin/env python3
"""A fourth source for company-brain-lite: a wiki of pages an LLM writes about people and companies.

The pages are markdown files with a few details at the top (see WIKI.md for the format). This module reads a
folder of them, keeps a full-text index in memory, and answers the /wiki endpoints that taxi/src/wiki.taxi
describes. Orbital never reads the files: it asks here, and joins what comes back to the CRM, the calendar and
the notes on EmailAddress and CompanyId. Python standard library only.

    WIKI_DIR=/path/to/your/pages python3 feeds/feeds.py      # serve your own pages

The index is rebuilt only when a page is added, removed or changed. A broken page stops the service at start
with the file's name, so a bad page never serves half an answer.
"""
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA_DIR = Path(os.environ.get("BRAIN_DATA_DIR") or Path(__file__).resolve().parent / "data")
WIKI_DIR = Path(os.environ.get("WIKI_DIR") or DATA_DIR / "wiki")
KINDS = ("person", "company", "theme")
SEARCH_LIMIT = 8
RECHECK_SECONDS = 1.0     # how often a request looks at the folder for changed pages
_WORD = re.compile(r"[A-Za-z0-9]+")
_LOCK = threading.Lock()
_CACHE = {"key": None, "wiki": None, "checked": 0.0, "for": None}


class PageError(ValueError):
    """A page that does not follow the format. Says which file and why."""


# ---- reading a page ------------------------------------------------------------------------------------------

def _scalar(text):
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return text


def parse_front_matter(text):
    """(details, body) for a page. The details are the lines between the first two `---` lines: `key: value`,
    a list of plain values (`  - value`), or a list of small records (`  - key: value` then `    key: value`).
    That is the whole format; anything else is a PageError."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise PageError("the page does not start with a `---` line")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise PageError("the details at the top are not closed with a second `---` line") from None
    details, key, item = {}, None, None
    for n, raw in enumerate(lines[1:end], start=2):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()
        if indent == 0:
            if ":" not in line:
                raise PageError(f"line {n}: expected `key: value`")
            key, _, value = line.partition(":")
            key = key.strip()
            details[key] = _scalar(value) if value.strip() else []
            item = None
        elif key is None or not isinstance(details.get(key), list):
            raise PageError(f"line {n}: an indented line with no list above it")
        elif line.startswith("- "):
            entry = line[2:].strip()
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*:(\s|$)", entry):
                k, _, v = entry.partition(":")
                item = {k.strip(): _scalar(v)}
                details[key].append(item)
            else:
                item = None
                details[key].append(_scalar(entry))
        elif item is not None and ":" in line:
            k, _, v = line.partition(":")
            item[k.strip()] = _scalar(v)
        else:
            raise PageError(f"line {n}: expected `- value` or `key: value`")
    return details, "\n".join(lines[end + 1:]).strip("\n")


def lede_of(body):
    """The first paragraph that is not a heading: what a page says about its subject in one breath."""
    para = []
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("#") or (not s and not para):
            continue
        if not s:
            break
        para.append(s)
    return " ".join(para)


def _today(tz=None):
    if tz is None:
        name = os.environ.get("DEMO_TZ", "UTC")
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(name)
        except Exception:  # no tz database in the image, or an unknown name
            tz = timezone.utc
    return datetime.now(tz).date()


def read_page(path, today):
    try:
        details, body = parse_front_matter(Path(path).read_text(encoding="utf-8"))
    except PageError as e:
        raise PageError(f"{Path(path).name}: {e}") from None
    for need in ("id", "title", "kind"):
        if not str(details.get(need) or "").strip():
            raise PageError(f"{Path(path).name}: `{need}` is missing")
    if details["kind"] not in KINDS:
        raise PageError(f"{Path(path).name}: kind must be one of {', '.join(KINDS)}")
    if "generated_on" in details:
        generated = str(details["generated_on"])
    else:  # the demo writes dates as days from today, like the other demo sources
        generated = (today + timedelta(days=int(details.get("generated_day", 0)))).isoformat()
    sources = details.get("sources") or []
    if not isinstance(sources, list):
        raise PageError(f"{Path(path).name}: `sources` must be a list")
    return {
        "page_id": str(details["id"]), "title": str(details["title"]), "kind": details["kind"],
        "lede": lede_of(body), "generated_on": generated, "model": str(details.get("model") or ""),
        "source_count": len(sources),
        "email": str(details["email"]).lower() if details.get("email") else None,
        "company_id": str(details["company_id"]) if details.get("company_id") else None,
        "_sources": sources, "_text": body,
    }


# ---- the index -----------------------------------------------------------------------------------------------

def page_files(folder):
    """The pages in a folder: its .md files, in name order. Hidden files are left alone (editors and macOS
    leave `.name.md` files beside the real ones)."""
    return sorted(p for p in Path(folder).glob("*.md") if not p.name.startswith("."))


class Wiki:
    """Every page in one folder, with a full-text index over titles and text."""

    def __init__(self, folder=None, today=None):
        self.folder = Path(folder or WIKI_DIR)
        self.today = today or _today()
        self.pages = {}
        for path in page_files(self.folder):
            page = read_page(path, self.today)
            if page["page_id"] in self.pages:
                raise PageError(f"{path.name}: the id {page['page_id']} is used by two pages")
            self.pages[page["page_id"]] = page
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        try:
            self.db.execute("CREATE VIRTUAL TABLE pages USING fts5(page_id UNINDEXED, title, body)")
            self.db.executemany("INSERT INTO pages VALUES (?, ?, ?)",
                                [(p["page_id"], p["title"], p["_text"]) for p in self.pages.values()])
            self.fts = True
        except sqlite3.OperationalError:   # an SQLite built without FTS5: search still works, just plainer
            self.fts = False

    @staticmethod
    def _row(page, *keys):
        return {k: page[k] for k in keys}

    def _summary(self, page):
        return self._row(page, "page_id", "title", "kind", "lede", "generated_on", "model", "source_count",
                         "email", "company_id")

    def _hop(self, page):
        return self._row(page, "page_id", "title", "lede", "generated_on", "source_count")

    def pages_of(self, kind):
        kind = (kind or "").strip().lower()
        if kind not in KINDS + ("all",):
            raise ValueError(f"kind must be one of {', '.join(KINDS)} or all")
        rows = [self._summary(p) for p in self.pages.values() if kind in ("all", p["kind"])]
        return sorted(rows, key=lambda r: (r["kind"], r["title"]))

    def page_by_id(self, page_id):
        page = self.pages.get((page_id or "").strip())
        if not page:
            raise LookupError(f"no page with id {page_id!r}")
        return self._summary(page)

    def for_person(self, email):
        email = (email or "").strip().lower()
        for page in self.pages.values():
            if page["kind"] == "person" and page["email"] == email:
                return self._hop(page)
        raise LookupError(f"no person page for {email!r}")

    def for_company(self, company_id):
        company_id = (company_id or "").strip()
        for page in self.pages.values():
            if page["kind"] == "company" and page["company_id"] == company_id:
                return self._hop(page)
        raise LookupError(f"no company page for {company_id!r}")

    def text_of(self, page_id):
        page = self.pages.get((page_id or "").strip())
        if not page:
            raise LookupError(f"no page with id {page_id!r}")
        return {"page_id": page["page_id"], "title": page["title"], "text": page["_text"]}

    def search(self, q):
        words = [w.lower() for w in _WORD.findall(q or "")]
        if not words:
            raise ValueError("q must hold at least one word")
        hits = []
        if self.fts:
            match = " OR ".join(f'"{w}"' for w in dict.fromkeys(words))
            with _LOCK:
                # Rank first, then cut snippets for the few pages returned: a snippet for every matching
                # page made a common word cost hundreds of milliseconds on 1,400 pages.
                ranked = self.db.execute(
                    "SELECT rowid, page_id, bm25(pages, 0.0, 6.0, 1.0) FROM pages WHERE pages MATCH ? "
                    "ORDER BY 3 LIMIT ?", (match, SEARCH_LIMIT)).fetchall()
                for rowid, pid, score in ranked:
                    snip = self.db.execute(
                        "SELECT snippet(pages, 2, '', '', ' … ', 18) FROM pages WHERE pages MATCH ? AND rowid = ?",
                        (match, rowid)).fetchone()[0]
                    hits.append((pid, " ".join(snip.split()), round(-score, 3)))
        else:
            for page in self.pages.values():
                text = (page["title"] + " " + page["_text"]).lower()
                score = sum(text.count(w) for w in words) + 5 * sum(w in page["title"].lower() for w in words)
                if score:   # shorter pages first, as the full-text index does: a long page mentions everything
                    hits.append((page["page_id"], page["lede"][:160], round(score / len(text.split()) ** 0.5, 3)))
            hits = sorted(hits, key=lambda h: -h[2])[:SEARCH_LIMIT]
        out = []
        for page_id, snippet, score in hits:
            page = self.pages[page_id]
            out.append(dict(self._row(page, "page_id", "title", "kind", "email", "company_id"),
                            snippet=snippet, score=score))
        return out


def current(folder=None, today=None):
    """The wiki for the folder as it is now. Rebuilt only when a page's name, size or time has changed, or the
    day has rolled over (the demo's dates are days from today). The folder is looked at no more than once every
    RECHECK_SECONDS, so a busy service does not stat every page on every request; an edit shows within that time."""
    folder = Path(folder or WIKI_DIR)
    today = today or _today()
    with _LOCK:
        if (_CACHE["wiki"] is not None and _CACHE["for"] == (str(folder), today)
                and time.monotonic() - _CACHE["checked"] < RECHECK_SECONDS):
            return _CACHE["wiki"]
    try:
        stamp = tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in page_files(folder))
    except OSError:
        stamp = ()
    key = (str(folder), today, stamp)
    with _LOCK:
        if _CACHE["key"] != key:
            _CACHE["wiki"], _CACHE["key"] = Wiki(folder, today), key
        _CACHE["checked"], _CACHE["for"] = time.monotonic(), (str(folder), today)
        return _CACHE["wiki"]


# path -> (query parameter, method). feeds.py serves these beside its own routes: ValueError is a 400,
# LookupError a 404.
ROUTES = {
    "/wiki/pages": ("kind", "pages_of"),
    "/wiki/pages/by-id": ("id", "page_by_id"),
    "/wiki/pages/for-person": ("email", "for_person"),
    "/wiki/pages/for-company": ("id", "for_company"),
    "/wiki/search": ("q", "search"),
    "/wiki/text": ("id", "text_of"),
}
