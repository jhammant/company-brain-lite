#!/usr/bin/env python3
"""Import Markdown notes and tasks, including notes in nested folders."""
import argparse
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))  # works with python3 -I too
from import_common import EMAIL, ISO_DAY, iso_day, owner_email, record_id, report, write_feed

TASK = re.compile(r"^\s*-\s+\[([ xX])\]\s+(.*)")
DUE = re.compile(r"(?:\bdue:\s*|📅\s*)(\d{4}-\d{2}-\d{2})\b", re.I)
INCOMING = re.compile(r"^(waiting:|@them:)\s*", re.I)


def front_matter(text):
    """Read just the scalar date/title and the inline or block people list."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = next((i for i in range(1, len(lines)) if lines[i].strip() in ("---", "...")), None)
    if end is None:
        raise ValueError("unclosed front matter")
    fields, key = {}, None
    for line in lines[1:end]:
        if key == "people" and line.lstrip().startswith("- "):
            fields[key] += " " + line.strip()[2:]
        elif line and not line[0].isspace():
            key, _, value = line.partition(":")
            key = key.strip().lower()
            fields[key] = value.strip().strip("\"'")
    return fields, "\n".join(lines[end + 1:]).strip()


def addresses(text):
    return list(dict.fromkeys(m[0].lower() for m in EMAIL.finditer(text)))


def contacts(folder):
    path = folder / "crm.json"
    aliases = defaultdict(set)
    if path.exists():
        crm = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(crm, dict) or not isinstance(crm.get("people"), list):
            raise ValueError("crm.json needs a people list")
        for person in crm["people"]:
            if not isinstance(person, dict) or not isinstance(person.get("email"), str):
                raise ValueError("crm.json has a person without an email address")
            email = person["email"].strip().lower()
            name = person.get("name", "").strip().casefold()
            names = {email.partition("@")[0]}
            if name:
                names.update((name, name.split()[0], name.replace(" ", "."), name.replace(" ", "-"),
                              name.replace(" ", ""), name.replace(" ", "_")))
            for alias in names:
                aliases[alias].add(email)
    return aliases


def counterparty(text, aliases, owner):
    for addr in addresses(text):
        if addr != owner:
            return addr
    text = text.casefold()
    for mention in re.finditer(r"(?<![\w@])@(?=\w)", text):
        rest = text[mention.end():]
        # Try the full name before its first token. Never choose between people sharing a handle.
        for end in reversed(list(re.finditer(r"(?<=\w)(?![\w-]|\.(?=\w))", rest))):
            alias = rest[:end.start()]
            if alias in aliases:
                matches = aliases[alias] - {owner}
                if len(matches) == 1:
                    return next(iter(matches))
                break
    return ""


def commitments(body, relative, owner, aliases):
    fence = ""
    for line_no, line in enumerate(body.splitlines(), 1):
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence):
                fence = ""
            continue
        match = TASK.match(line) if not fence else None
        if not match:
            continue
        checked, text = match.groups()
        incoming = INCOMING.match(text)
        if incoming:
            text = text[incoming.end():]
        other = counterparty(text, aliases, owner)
        if not other:
            report(f"{relative}: skipped task on body line {line_no} (no matching counterparty)")
            continue
        due = DUE.search(text)
        due_date = iso_day(due[1]).isoformat() if due else ""
        if due:
            text = (text[:due.start()] + text[due.end():]).strip()
        # The address only says who the promise is with; it is kept as the counterparty, not in the words.
        words = re.sub(r"\s{2,}", " ", EMAIL.sub("", text)).strip(" ,;:-")
        text = re.sub(r"\s+(?:with|to|for|from)$", "", words, flags=re.I) or text
        yield {"commitment_id": record_id("k", relative, line_no), "counterparty": other,
               "text": text, "direction": "they_owe" if incoming else "i_owe", "due": due_date,
               "status": "done" if checked.lower() == "x" else "open", "meeting_id": ""}


def import_notes(folder, owner, out):
    if not folder.is_dir():
        raise ValueError(f"{folder}: expected a notes folder")
    aliases = contacts(out)
    tz = ZoneInfo(os.environ.get("DEMO_TZ", "Europe/London"))
    notes, tasks = [], []
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if path.suffix.lower() != ".md" or not path.is_file() or any(p.startswith(".") for p in rel.parts):
            continue
        relative = rel.as_posix()
        try:
            fields, body = front_matter(path.read_text(encoding="utf-8-sig"))
            people = addresses(fields.get("people", "")) or addresses(body)
            tasks.extend(commitments(body, relative, owner, aliases))
            if not people:
                report(f"{relative}: skipped note (no people or email addresses)")
                continue
            file_date = ISO_DAY.search(path.stem)
            day = fields.get("date") or (file_date[0] if file_date else "")
            when = iso_day(day) if day else datetime.fromtimestamp(path.stat().st_mtime, tz).date()
            heading = re.search(r"^#\s+(.+)$", body, re.M)
            title = fields.get("title") or (heading[1].strip() if heading else path.stem)
            for email in people:
                notes.append({"note_id": record_id("n", relative, email), "about": email, "date": when.isoformat(),
                              "title": title, "text": body, "meeting_id": ""})
        except ValueError as error:
            raise ValueError(f"{relative}: {error}") from None
    return {"notes": notes, "commitments": tasks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--me", required=True, type=owner_email)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    data = import_notes(args.folder, args.me, args.out)
    write_feed(args.out, "notes.json", data)
    print(f"Wrote {len(data['notes'])} notes and {len(data['commitments'])} commitments.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))
