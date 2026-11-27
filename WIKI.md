# The wiki source

A fourth source for the company brain: a wiki of pages an LLM writes about each person and company, citing what
it read. Orbital joins it to the CRM, the calendar and the notes, so you can ask "who am I meeting this week,
what does the wiki say about each of them, and what do I owe them?" in one query.

Orbital never opens a file. A small service reads the folder of pages, keeps a search index, and answers over
HTTP. The Taxi in `taxi/src/wiki.taxi` describes that service, and the shared types do the joining.

## Try it

```bash
make up
python3 scripts/check_wiki.py     # asks Orbital four joined questions and checks the answers
```

The four questions are in `queries/wiki.taxiql`. The first one searches the wiki and follows each hit to the CRM:

```taxiql
given { brain.WikiQuery = 'antwerp hub' }
find { brain.WikiHit[] } as {
   page    : brain.WikiTitle
   snippet : brain.WikiSnippet
   name    : brain.PersonName
   company : brain.CompanyName
}[]
```

## The page format

A page is a markdown file. A few details sit at the top between two `---` lines, and the text follows.

```markdown
---
id: person/priya-natarajan
title: Priya Natarajan
kind: person
email: priya@haldenfreight.example
generated_on: 2026-11-24
model: the model that wrote it
sources:
  - label: S1
    type: crm
    ref: crm/people/p-04
  - label: S2
    type: meeting
    ref: calendar/meetings/m-12
---

# Priya Natarajan

Priya Natarajan is Head of Operations at Halden Freight and is based in Rotterdam [S1].

## Meetings

- Expansion to the Antwerp hub: sizing, timeline, who runs it at their end. [S2]
```

| Detail | Needed | What it is |
| --- | --- | --- |
| `id` | yes | A name for the page that never changes, unique in the folder. |
| `title` | yes | What the page is called. |
| `kind` | yes | `person`, `company` or `theme`. |
| `email` | on a person page | The person's address. This is the join key: it is the same `EmailAddress` type the CRM and the calendar use. |
| `company_id` | on a company page | The CRM's id for the company. This is the join key for company pages. |
| `generated_on` | no | The day the page was written, as `2026-11-24`. |
| `model` | no | What wrote it. |
| `sources` | no | What the page read. Each has a `label` (the `[S1]` mark used in the text), a `type` and a `ref`. |

Other details are allowed and ignored. A page with no `email` and no `company_id` is still listed and searched;
it just has nothing to join on.

The first paragraph under the heading is the page's lede. It is what Orbital returns unless you ask for the
whole text, so write it to stand alone.

The demo's own pages use `generated_day: -1` (days from today) in place of `generated_on`, like the rest of the
demo data, so the dates never look stale.

## Use your own pages

```bash
WIKI_DIR=/path/to/your/pages python3 feeds/feeds.py
```

Or mount the folder over `feeds/data/wiki` in `docker-compose.yml`. The service checks every page when it
starts and stops with the file's name if one does not follow the format. The index is rebuilt only when a page
is added, removed or changed, and the folder is looked at once a second at most, so an edit shows within a second.

For the joins to work, the `email` on a person page must be an address your CRM knows, and the `company_id` on
a company page must be the id your CRM uses. Pages that match nothing are still searchable.

## What Orbital can ask

| Ask | Give | Get back |
| --- | --- | --- |
| List pages | `WikiKindFilter`: `person`, `company`, `theme` or `all` | `WikiPage[]` |
| Search | `WikiQuery`: the words to look for | `WikiHit[]`, best match first, at most 8 |
| A person's page | an `EmailAddress` (from any source) | `PersonWiki` |
| A company's page | a `CompanyId` (from any source) | `CompanyWiki` |
| One page's details | a `WikiPageId` | `WikiPage` |
| One page's whole text | a `WikiPageId` | `WikiPageText` |

Inside another row, project `brain.PersonWiki` or `brain.CompanyWiki`: Orbital reaches them from that row's
address or company id. The whole text is only ever returned for one page id at a time.

## The demo pages

`scripts/make_wiki.py` writes the 21 demo pages from the made-up CRM, calendar and notes. A template stands in
for the LLM, so the demo needs no model and no key, and every sentence can be traced to the made-up data.
Run it again after changing the demo data; a test checks the committed pages are what it writes.

## Limits

- Search is word matching with ranking (SQLite's full-text index). It does not understand meaning: "pricing"
  will not find "cost".
- The service has no sign-in. Run it where only Orbital can reach it, as the compose file does.
- It reads pages; it does not write them. Generating pages from your own records is your LLM's job.
