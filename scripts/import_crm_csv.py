#!/usr/bin/env python3
"""Suggest a field map from CSV headers, then import the confirmed map."""
import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))  # works with python3 -I too
from import_common import EMAIL, record_id, report, write_feed

# The first matching header wins. Keep specific export labels ahead of generic ones.
PEOPLE = {
    "email": ("email", "email address", "primary email", "email addresses", "person email work",
              "person email primary", "person email", "email work", "work email", "person email home",
              "person email other", "person email address", "contact email", "work email address", "mail"),
    "person_id": ("person id", "contact id", "record id", "person record id", "id"),
    "name": ("full name", "person name", "contact name", "name"),
    "first_name": ("first name", "person first name", "given name"),
    "last_name": ("last name", "person last name", "family name", "surname"),
    "company_name": ("associated company primary", "associated company", "associated company name",
                     "company name", "account name", "person organization name",
                     "person organization", "person organisation", "organization name", "organization",
                     "organisation", "company", "account"),
    "company_id": ("associated company ids primary", "associated company ids", "associated company id",
                   "company id", "account id", "organization id", "person organization id"),
    "domain": ("company domain name", "company domain", "domain"),
    "title": ("job title", "person job title", "position", "title"),
    "city": ("mailing city", "city", "person city", "primary location city"),
    "is_me": ("is me",),
}
COMPANIES = {
    "company_id": ("company id", "account id", "organization id", "record id", "id"),
    "name": ("company name", "account name", "organization name", "organisation name", "name"),
    "domain": ("company domain name", "domain", "domains", "website", "website url", "organization website"),
    "sector": ("industry", "sector", "organization industry", "categories"),
    "stage": ("relationship stage", "lifecycle stage", "stage", "account type", "type"),
    "owner": ("company owner", "account owner", "organization owner", "record owner", "owner"),
}


def key(value):
    return re.sub(r"[\W_]+", "", value.casefold())


def reader(stream):
    header = stream.readline()
    stream.seek(0)
    if not header.strip():
        raise ValueError(f"{stream.name}: empty CSV")
    try:
        dialect = csv.Sniffer().sniff(header, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = csv.DictReader(stream, dialect=dialect)
    if len(rows.fieldnames) != len(set(rows.fieldnames)):
        raise ValueError(f"{stream.name}: duplicate column names")
    return rows


def suggest(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        headers = {key(h): h for h in reader(stream).fieldnames}
    person_labels = PEOPLE["person_id"][:2] + PEOPLE["first_name"] + PEOPLE["last_name"]
    is_people = any(key(h) in headers for h in person_labels) or re.search("people|contact", path.stem, re.I)
    if not is_people and not re.search("compan|account|organi[sz]ation", path.stem, re.I):
        is_people = any(key(h) in headers for h in PEOPLE["email"])
    kind = "people" if is_people else "companies"
    fields = PEOPLE if kind == "people" else COMPANIES
    mapping = {}
    for field, aliases in fields.items():
        for alias in aliases:
            if key(alias) in headers:
                confidence = "medium" if alias in ("type", "id", "name", "website", "categories") else "high"
                mapping[field] = {"column": headers[key(alias)], "confidence": confidence}
                break
    return kind, mapping


def records(path, mapping, fields):
    if not isinstance(mapping, dict) or mapping.keys() - fields.keys():
        raise ValueError(f"{path}: expected a map of known fields")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = reader(stream)
        columns = {}
        for field, spec in mapping.items():
            column = spec.get("column") if isinstance(spec, dict) else spec
            if column is None or column == "":
                continue
            if column not in rows.fieldnames:
                raise ValueError(f"{path}: unknown column {column!r} for {field}")
            columns[field] = column
        if fields is PEOPLE and "email" not in columns:
            raise ValueError(f"{path}: map an email column for people")
        if fields is COMPANIES and not ({"company_id", "name", "domain"} & columns.keys()):
            raise ValueError(f"{path}: map a company ID, name or domain")
        for row in rows:
            if None in row:
                raise ValueError(f"{path}:{rows.line_num}: more values than columns")
            yield rows.line_num, {f: (row.get(columns.get(f)) or "").strip() for f in fields}


def domain_of(value):
    if not value:
        return ""
    first = re.split(r"\s*[,;]\s*", value, maxsplit=1)[0]
    host = urlsplit(first if "://" in first else "//" + first).hostname or ""
    return host.lower().removeprefix("www.")


def slug(value):
    folded = unicodedata.normalize("NFKD", value.casefold())
    clean = "".join(c for c in folded if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", "-", clean).strip("-") or record_id("c", value)


class Companies:
    def __init__(self):
        self.by_id = {}
        self.names = defaultdict(set)
        self.domains = defaultdict(set)

    def add(self, row):
        cid = row["company_id"] or slug(row["name"] or row["domain"])
        row["company_id"] = cid
        if cid in self.by_id and self.by_id[cid] != row:
            raise ValueError(f"conflicting company records for {cid!r}. Map distinct company IDs")
        self.by_id[cid] = row
        if row["name"]:
            self.names[row["name"].casefold()].add(cid)
        if row["domain"]:
            self.domains[row["domain"]].add(cid)
        return cid

    def link(self, person):
        cid, name = person["company_id"], person["company_name"]
        if cid in self.by_id:
            return cid
        domain = domain_of(person["domain"])
        if not cid:
            matches = self.names.get(name.casefold()) or self.domains.get(domain or person["email"].partition("@")[2])
            if matches:
                return next(iter(matches)) if len(matches) == 1 else ""
        if not (name or domain):
            return cid
        return self.add(dict.fromkeys(COMPANIES, "") | {"company_id": cid, "name": name, "domain": domain})


def import_crm(mapping, people_path, companies_path):
    companies = Companies()
    if companies_path:
        for line, row in records(companies_path, mapping.get("companies"), COMPANIES):
            row["domain"] = domain_of(row["domain"])
            if row["company_id"] or row["name"] or row["domain"]:
                companies.add(row)
            else:
                report(f"{companies_path.name}:{line}: skipped company without ID, name or domain")
    people, affiliations = {}, {}
    ids = set()
    for line, row in records(people_path, mapping.get("people"), PEOPLE):
        # A multi-value column (for example Attio Email addresses) lists the primary address first.
        email = row["email"] = re.split(r"\s*[,;]\s*", row["email"].lower(), maxsplit=1)[0]
        if not EMAIL.fullmatch(email):
            reason = "no email" if not email else "invalid email"
            report(f"{people_path.name}:{line}: skipped person ({reason})")
            continue
        name = row["name"] or " ".join(filter(None, (row["first_name"], row["last_name"])))
        pid = row["person_id"] or record_id("p", email)
        if email in people or pid in ids:
            report(f"{people_path.name}:{line}: skipped duplicate email or person ID")
            continue
        me = row["is_me"].casefold()
        if me not in ("", "false", "no", "0", "true", "yes", "1"):
            raise ValueError(f"{people_path.name}:{line}: invalid is_me value")
        # The feeds model one company per person. A multi-association export needs its primary column mapped.
        if re.search("[;,]", row["company_id"]):
            raise ValueError(f"{people_path.name}:{line}: map a single primary company ID")
        people[email] = {"person_id": pid, "email": email, "name": name, "company_id": "",
                         "title": row["title"], "city": row["city"], "is_me": me in ("true", "yes", "1")}
        affiliations[email] = row
        ids.add(pid)
    # Resolve explicit affiliations first, even when a domain-only contact appears earlier in the CSV.
    inferred = defaultdict(set)
    for row in sorted(affiliations.values(), key=lambda p: not p["company_id"]):
        if row["company_id"] or row["company_name"] or row["domain"]:
            cid = companies.link(row)
            people[row["email"]]["company_id"] = cid
            if cid in companies.by_id:
                inferred[row["email"].partition("@")[2]].add(cid)
    for email, row in affiliations.items():
        if row["company_id"] or row["company_name"] or row["domain"]:
            continue
        domain = email.partition("@")[2]
        matches = companies.domains.get(domain) or inferred[domain]
        if len(matches) == 1:
            people[email]["company_id"] = next(iter(matches))
    return {"companies": list(companies.by_id.values()), "people": list(people.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--suggest", nargs="+", type=Path, metavar="CSV")
    mode.add_argument("--map", type=Path, help="confirmed suggestion; field values can also be column names")
    parser.add_argument("--people", type=Path)
    parser.add_argument("--companies", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.suggest:
        proposals = [(str(p), *suggest(p)) for p in args.suggest]
        kinds = [kind for _, kind, _ in proposals]
        if len(set(kinds)) == len(kinds):
            result = {kind: fields for _, kind, fields in proposals}
        else:  # Each file has its own usable mapping when several exports are of the same kind.
            result = {path: {kind: fields} for path, kind, fields in proposals}
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    if not (args.people and args.out):
        parser.error("--map requires --people and --out")
    mapping = json.loads(args.map.read_text(encoding="utf-8-sig"))
    if not isinstance(mapping, dict):
        raise ValueError("expected a map with a people section")
    data = import_crm(mapping, args.people, args.companies)
    write_feed(args.out, "crm.json", data)
    print(f"Wrote {len(data['people'])} people and {len(data['companies'])} companies.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, csv.Error) as error:
        sys.exit(str(error))
