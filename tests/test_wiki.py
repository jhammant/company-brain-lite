"""Tests for the wiki source. Standard library only, no Docker:

    python3 -m unittest discover -s tests
"""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "feeds"))

import feeds  # noqa: E402
import wiki  # noqa: E402

TODAY = date(2026, 3, 4)
PAGE = """---
id: person/ada-example
title: Ada Example
kind: person
email: Ada@Example.test
generated_on: 2026-02-01
model: "some-model: v2"
sources:
  - label: S1
    type: crm
    ref: crm/people/p-99
  - label: S2
    type: note
    ref: notes/notes/n-99
tags:
  - renewal
  - board
---

# Ada Example

Ada runs procurement and signs the renewal [S1].
She asked for a quieter rollout.

## Later

Something about turbines [S2].
"""


def demo():
    return wiki.Wiki(today=TODAY)


class FormatTest(unittest.TestCase):
    def test_details_lists_and_records_are_read(self):
        details, body = wiki.parse_front_matter(PAGE)
        self.assertEqual(details["id"], "person/ada-example")
        self.assertEqual(details["model"], "some-model: v2")            # a quoted value keeps its colon
        self.assertEqual(details["tags"], ["renewal", "board"])
        self.assertEqual(details["sources"][1], {"label": "S2", "type": "note", "ref": "notes/notes/n-99"})
        self.assertTrue(body.startswith("# Ada Example"))

    def test_lede_is_the_first_paragraph_after_the_heading(self):
        _, body = wiki.parse_front_matter(PAGE)
        self.assertEqual(wiki.lede_of(body),
                         "Ada runs procurement and signs the renewal [S1]. She asked for a quieter rollout.")

    def test_a_page_of_your_own_is_served(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "ada.md").write_text(PAGE, encoding="utf-8")
            w = wiki.Wiki(d, today=TODAY)
            row = w.page_by_id("person/ada-example")
            self.assertEqual((row["email"], row["generated_on"], row["source_count"]),
                             ("ada@example.test", "2026-02-01", 2))             # the address is lower-cased
            self.assertEqual(w.for_person("ADA@example.test")["title"], "Ada Example")
            self.assertEqual(w.search("turbines")[0]["page_id"], "person/ada-example")

    def test_a_broken_page_names_the_file(self):
        cases = {
            "no-start.md": "# just markdown\n",
            "unclosed.md": "---\nid: x\ntitle: X\nkind: person\n",
            "no-title.md": "---\nid: x\nkind: person\n---\nbody\n",
            "bad-kind.md": "---\nid: x\ntitle: X\nkind: gossip\n---\nbody\n",
            "stray.md": "---\nid: x\n  - floating\n---\nbody\n",
        }
        for name, text in cases.items():
            with tempfile.TemporaryDirectory() as d:
                Path(d, name).write_text(text, encoding="utf-8")
                with self.assertRaises(wiki.PageError) as caught:
                    wiki.Wiki(d, today=TODAY)
                self.assertIn(name, str(caught.exception))

    def test_hidden_files_are_not_pages(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "ada.md").write_text(PAGE, encoding="utf-8")
            Path(d, "._ada.md").write_bytes(b"\x00\x05\x16\x07\xa3 not text")      # what macOS leaves in a tar
            self.assertEqual(list(wiki.Wiki(d, today=TODAY).pages), ["person/ada-example"])

    def test_the_folder_is_not_restatted_on_every_request_and_an_edit_still_shows(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "ada.md").write_text(PAGE, encoding="utf-8")
            first = wiki.current(d, TODAY)
            looks = []
            real = wiki.page_files
            wiki.page_files = lambda folder: looks.append(1) or real(folder)
            try:
                for _ in range(50):
                    self.assertIs(wiki.current(d, TODAY), first)
                self.assertEqual(looks, [])                               # inside the recheck time: no stats at all
                Path(d, "bob.md").write_text(PAGE.replace("ada-example", "bob-example").replace("Ada", "Bob"),
                                             encoding="utf-8")
                wiki._CACHE["checked"] -= wiki.RECHECK_SECONDS + 0.1      # as if a second had passed
                self.assertEqual(len(wiki.current(d, TODAY).pages), 2)
            finally:
                wiki.page_files = real

    def test_a_common_word_returns_snippets_for_the_top_pages_only(self):
        w = demo()
        hits = w.search("the")
        self.assertEqual(len(hits), wiki.SEARCH_LIMIT)
        self.assertTrue(all(h["snippet"] for h in hits))

    def test_two_pages_cannot_share_an_id(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "a.md").write_text(PAGE, encoding="utf-8")
            Path(d, "b.md").write_text(PAGE, encoding="utf-8")
            with self.assertRaises(wiki.PageError):
                wiki.Wiki(d, today=TODAY)


class DemoWikiTest(unittest.TestCase):
    def test_every_page_joins_to_the_crm(self):
        crm = json.load(open(ROOT / "feeds" / "data" / "crm.json"))
        emails = {p["email"].lower() for p in crm["people"] if not p["is_me"]}
        company_ids = {c["company_id"] for c in crm["companies"] if c["stage"] != "us"}
        w = demo()
        self.assertEqual({p["email"] for p in w.pages_of("person")}, emails)
        self.assertEqual({p["company_id"] for p in w.pages_of("company")}, company_ids)
        self.assertEqual(len(w.pages_of("all")), len(emails) + len(company_ids))

    def test_dates_follow_today_like_the_other_demo_sources(self):
        self.assertEqual(demo().for_person("priya@haldenfreight.example")["generated_on"], "2026-03-03")

    def test_every_citation_mark_has_a_source(self):
        for page in demo().pages.values():
            labels = {s["label"] for s in page["_sources"]}
            import re
            used = set(re.findall(r"\[(S\d+)\]", page["_text"]))
            self.assertTrue(used and used <= labels, page["page_id"])

    def test_the_committed_pages_are_what_the_generator_writes(self):
        before = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "feeds" / "data" / "wiki").glob("*.md")}
        subprocess.run([sys.executable, str(ROOT / "scripts" / "make_wiki.py")], check=True, capture_output=True)
        after = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "feeds" / "data" / "wiki").glob("*.md")}
        self.assertEqual(before, after)

    def test_search_ranks_the_person_who_owns_the_topic_first(self):
        hits = demo().search("Antwerp hub budget")
        self.assertEqual(hits[0]["page_id"], "person/priya-natarajan")
        self.assertEqual(hits[0]["email"], "priya@haldenfreight.example")
        self.assertIn("Antwerp", hits[0]["snippet"])
        self.assertTrue(all(a["score"] >= b["score"] for a, b in zip(hits, hits[1:])))
        self.assertLessEqual(len(hits), wiki.SEARCH_LIMIT)

    def test_search_without_fts_still_answers(self):
        w = demo()
        w.fts = False
        hits = w.search("Antwerp hub budget")
        self.assertIn("Priya Natarajan", [h["title"] for h in hits[:2]])
        self.assertEqual(set(hits[0]), {"page_id", "title", "kind", "email", "company_id", "snippet", "score"})

    def test_search_words_cannot_break_the_query(self):
        w = demo()
        self.assertEqual(w.search('zzqx" OR title:* NEAR('), w.search("zzqx OR title NEAR"))   # only the words count
        self.assertEqual(w.search("zzqx"), [])
        with self.assertRaises(ValueError):
            w.search("  ?!  ")

    def test_hop_rows_carry_no_join_key(self):
        row = demo().for_company("c-02")
        self.assertEqual(row["title"], "Halden Freight")
        self.assertNotIn("company_id", row)
        with self.assertRaises(LookupError):
            demo().for_company("c-01")              # our own company has no page

    def test_text_is_only_reachable_by_id(self):
        text = demo().text_of("person/priya-natarajan")["text"]
        self.assertTrue(text.startswith("# Priya Natarajan"))
        with self.assertRaises(LookupError):
            demo().text_of("person/nobody")


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), feeds.Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_the_endpoints_the_taxi_describes(self):
        self.assertEqual(len(self.get("/wiki/pages?kind=company")[1]), 7)
        self.assertEqual(self.get("/wiki/pages/by-id?id=company/halden-freight")[1]["company_id"], "c-02")
        self.assertEqual(self.get("/wiki/pages/for-person?email=priya@haldenfreight.example")[1]["title"],
                         "Priya Natarajan")
        self.assertEqual(self.get("/wiki/pages/for-company?id=c-02")[1]["page_id"], "company/halden-freight")
        self.assertEqual(self.get("/wiki/search?q=antwerp%20hub")[1][0]["kind"], "person")
        self.assertIn("## Meetings", self.get("/wiki/text?id=person/priya-natarajan")[1]["text"])

    def test_bad_requests_and_misses(self):
        self.assertEqual(self.get("/wiki/pages?kind=gossip")[0], 400)
        self.assertEqual(self.get("/wiki/pages")[0], 400)                  # the filter is required
        self.assertEqual(self.get("/wiki/search?q=")[0], 400)
        self.assertEqual(self.get("/wiki/pages/for-person?email=nobody@example.test")[0], 404)
        self.assertEqual(self.get("/wiki/text?id=person/nobody")[0], 404)

    def test_the_other_sources_still_answer(self):
        self.assertEqual(self.get("/crm/people/by-email?email=priya@haldenfreight.example")[1]["name"],
                         "Priya Natarajan")


class TaxiMatchesFeedsTest(unittest.TestCase):
    def test_every_wiki_operation_has_an_endpoint_and_every_field_is_served(self):
        import re
        taxi = (ROOT / "taxi" / "src" / "wiki.taxi").read_text(encoding="utf-8")
        urls = {"/wiki" + u.split("?")[0] for u in re.findall(r'url = "([^"]+)"', taxi)}
        self.assertEqual(urls, set(wiki.ROUTES))
        w = demo()
        served = {
            "WikiPage": w.pages_of("all")[0], "WikiHit": w.search("antwerp")[0],
            "PersonWiki": w.for_person("priya@haldenfreight.example"), "CompanyWiki": w.for_company("c-02"),
            "WikiPageText": w.text_of("person/priya-natarajan"),
        }
        for model, row in served.items():
            block = re.search(r"closed model " + model + r" \{(.*?)\n   \}", taxi, re.S).group(1)
            fields = set(re.findall(r'jsonPath\("\$\.([a-z_]+)"\)', block))
            self.assertEqual(fields, set(row), model)


if __name__ == "__main__":
    unittest.main()
