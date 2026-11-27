"""Run the onboarding commands on fake exports, then query their output through the feeds."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import date, datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "feeds"))
sys.path.insert(0, str(ROOT / "scripts"))

import feeds  # noqa: E402
import smoke  # noqa: E402

ME = "me@fernwood.example"
IRIS = "iris@aldermere.example"
MOSS = "moss@aldermere.example"


def command(script, *args, success=True):
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / script), *map(str, args)],
                            capture_output=True, text=True, env=dict(os.environ, DEMO_TZ="UTC"))
    if success and result.returncode:
        raise AssertionError(result.stderr + result.stdout)
    return result


def read(folder, filename):
    return json.loads((folder / filename).read_text(encoding="utf-8"))


def write(folder, filename, data):
    (folder / filename).write_text(json.dumps(data), encoding="utf-8")


class OnboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.data = Path(temp.name)
        contacts, companies = FIX / "hubspot-contacts.csv", FIX / "hubspot-companies.csv"
        result = command("import_crm_csv.py", "--suggest", companies, contacts)
        cls.mapping = json.loads(result.stdout)
        write(cls.data, "map.json", cls.mapping)
        cls.crm = command("import_crm_csv.py", "--map", cls.data / "map.json", "--people", contacts,
                          "--companies", companies, "--out", cls.data)
        cls.ics = command("import_ics.py", FIX / "calendar.ics", "--me", ME.upper(),
                          "--from", "2026-03-01", "--to", "2026-04-01", "--out", cls.data)
        cls.notes = command("import_notes.py", FIX / "notes", "--me", ME, "--out", cls.data)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def test_mapping_round_trip_and_both_company_links(self):
        data = read(self.data, "crm.json")
        column = self.mapping["people"]["person_id"]

        self.assertEqual(column["column"], "Record ID")
        self.assertIn("confidence", column)
        self.assertIn("no email", self.crm.stderr)
        self.assertEqual([p["email"] for p in data["people"]], [IRIS, MOSS])
        self.assertEqual([p["company_id"] for p in data["people"]], ["c-alder", "c-alder"])
        self.assertEqual(data["companies"], [{"company_id": "c-alder", "name": "Aldermere Works",
                                              "domain": "aldermere.example", "stage": "customer",
                                              "sector": "Design", "owner": ""}])
        self.assertEqual(data["people"][0]["name"], "Iris Vale")
        self.assertEqual(data["people"][1]["city"], "")

    def test_salesforce_contact_export_creates_only_known_companies(self):
        csv_path = FIX / "salesforce-contacts.csv"
        mapping = json.loads(command("import_crm_csv.py", "--suggest", csv_path).stdout)
        mapping["people"]["city"] = "MailingCity"
        write(self.work, "map.json", mapping)
        args = ("--map", self.work / "map.json", "--people", csv_path, "--out", self.work)

        command("import_crm_csv.py", *args)
        data = read(self.work, "crm.json")
        command("import_crm_csv.py", *args)

        self.assertEqual(read(self.work, "crm.json"), data)
        self.assertEqual(data["people"][0]["company_id"], "aldermere-works")
        self.assertEqual(data["people"][0]["city"], "Elmwick")
        self.assertEqual(len(data["companies"]), 1)
        self.assertEqual(data["companies"][0]["domain"], "")
        self.assertEqual(data["people"][1]["company_id"], "")

    def test_pipedrive_and_attio_header_suggestions_read_only_header(self):
        for header, expected in [("Person - Name,Person - Email - Work,Person - Organization",
                                  ["Person - Name", "Person - Email - Work", "Person - Organization"]),
                                 ("Name,Email addresses,Company", ["Name", "Email addresses", "Company"])]:
            path = self.work / "export.csv"
            path.write_text(header + "\n")

            mapping = json.loads(command("import_crm_csv.py", "--suggest", path).stdout)["people"]

            self.assertEqual([mapping[field]["column"] for field in ("name", "email", "company_name")], expected)

    def test_bad_mapping_does_not_overwrite_previous_import(self):
        path = FIX / "salesforce-contacts.csv"
        write(self.work, "map.json", {"people": {"email": "Not a column"}})
        write(self.work, "crm.json", {"previous": True})

        result = command("import_crm_csv.py", "--map", self.work / "map.json", "--people", path,
                         "--out", self.work, success=False)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown column", result.stderr)
        self.assertEqual(read(self.work, "crm.json"), {"previous": True})

    def test_company_links_use_later_rows_and_leave_ambiguous_domains_empty(self):
        path = self.work / "people.csv"
        path.write_text("Email,Company\n" + MOSS + ",\n" + IRIS + ",Aldermere Works\n"
                        "lark@reedmere.example,\nrow@reedmere.example,Elm Labs\nash@reedmere.example,Oak Works\n")
        write(self.work, "map.json", {"people": {"email": "Email", "company_name": "Company"}})

        command("import_crm_csv.py", "--map", self.work / "map.json", "--people", path, "--out", self.work)
        people = read(self.work, "crm.json")["people"]

        self.assertEqual([p["company_id"] for p in people], ["aldermere-works", "aldermere-works", "",
                                                              "elm-labs", "oak-works"])

    def test_recurring_calendar_handles_dst_count_exdate_and_folded_lines(self):
        data = read(self.data, "calendar.json")
        meetings = data["meetings"]
        series = [m for m in meetings if m["title"] == "Weekly design review"]

        self.assertEqual(data["owner"], ME)
        self.assertEqual([(m["date"], m["time"]) for m in series],
                         [("2026-03-02", "14:00"), ("2026-03-16", "13:00"), ("2026-03-18", "13:00"),
                          ("2026-03-30", "13:00")])
        self.assertEqual(len({m["meeting_id"] for m in meetings}), 5)
        self.assertEqual(series[0]["minutes"], 30)
        self.assertEqual(set(series[0]["attendees"]), {IRIS, MOSS})
        self.assertEqual(series[0]["organiser"], IRIS)
        self.assertEqual(series[0]["agenda"], "Plan, then review")
        self.assertEqual((meetings[1]["time"], meetings[1]["minutes"]), ("16:15", 45))
        self.assertIn("all-day", self.ics.stderr)
        self.assertIn("unsupported RRULE", self.ics.stderr)

    def test_daily_interval_byday_until_exdate_and_cancelled_exception(self):
        path = self.work / "series.ics"
        path.write_text("\n".join([
            "BEGIN:VCALENDAR", "BEGIN:VEVENT", "UID:daily", "DTSTART:20260301T120000Z",
            "RRULE:FREQ=DAILY;INTERVAL=2;BYDAY=MO,TU,WE,TH,FR;UNTIL=20260313T120000Z",
            "EXDATE:20260305T120000Z,20260311T120000Z", "ATTENDEE:mailto:" + IRIS, "END:VEVENT",
            "BEGIN:VEVENT", "UID:daily", "RECURRENCE-ID:20260309T120000Z", "STATUS:CANCELLED",
            "END:VEVENT", "END:VCALENDAR"]))

        command("import_ics.py", path, "--from", "2026-03-02", "--to", "2026-03-15", "--me", ME, "--out", self.work)

        self.assertEqual([r["date"] for r in read(self.work, "calendar.json")["meetings"]],
                         ["2026-03-03", "2026-03-13"])

    def test_calendar_relative_window_and_repeatable_ids(self):
        path = self.work / "today.ics"
        day = datetime.now(timezone.utc).date()
        path.write_text("\n".join(["BEGIN:VCALENDAR", "BEGIN:VEVENT", "UID:today",
                                   "DTSTART:" + day.strftime("%Y%m%d") + "T013000Z", "RRULE:FREQ=DAILY",
                                   "ATTENDEE:mailto:" + IRIS, "END:VEVENT", "END:VCALENDAR"]))
        args = (path, "--from", "-1", "--to", "0", "--me", ME, "--out", self.work)
        command("import_ics.py", *args)
        first = read(self.work, "calendar.json")

        command("import_ics.py", *args)

        self.assertEqual(first, read(self.work, "calendar.json"))
        self.assertEqual([r["date"] for r in first["meetings"]], [day.isoformat()])

    def test_markdown_dates_people_tasks_and_reports(self):
        data = read(self.data, "notes.json")
        plan = [n for n in data["notes"] if n["title"] == "Design review"]
        follow_up = next(n for n in data["notes"] if n["title"] == "Follow up")
        tasks = data["commitments"]

        self.assertEqual([(n["about"], n["date"]) for n in plan], [(IRIS, "2026-03-03"), (MOSS, "2026-03-03")])
        self.assertEqual((follow_up["about"], follow_up["date"]), (MOSS, "2026-03-05"))
        self.assertEqual([(c["counterparty"], c["direction"], c["status"], c["due"]) for c in tasks],
                         [(IRIS, "i_owe", "open", "2026-03-04"), (MOSS, "they_owe", "open", "2026-03-11"),
                          (IRIS, "they_owe", "done", ""), (MOSS, "i_owe", "open", "")])
        self.assertIn("private.md: skipped note", self.notes.stderr)
        self.assertIn("no matching counterparty", self.notes.stderr)

    def test_note_with_no_crm_uses_mtime_and_inline_people_list(self):
        path = self.work / "minutes.md"
        path.write_text(f"---\npeople: [{IRIS}, {MOSS}]\n---\n- [ ] Send file to {IRIS}\n")
        epoch = datetime(2026, 2, 2, 13, tzinfo=timezone.utc).timestamp()
        os.utime(path, (epoch, epoch))

        command("import_notes.py", self.work, "--me", ME, "--out", self.work)
        data = read(self.work, "notes.json")

        self.assertEqual({n["about"] for n in data["notes"]}, {IRIS, MOSS})
        self.assertEqual({n["date"] for n in data["notes"]}, {"2026-02-02"})
        self.assertEqual(data["commitments"][0]["counterparty"], IRIS)
        self.assertEqual(data["commitments"][0]["due"], "")

    def test_checker_accepts_demo_and_full_import(self):
        for directory, counts in [(self.data, ["2 people", "5 meetings", "3 notes", "4 commitments"]),
                                  (ROOT / "feeds" / "data", ["15 people", "20 meetings"])]:
            result = command("check_data.py", directory)
            self.assertTrue(all(count in result.stdout for count in counts))
            self.assertNotIn("Warning", result.stdout)

    def test_checker_reports_bad_links_and_exits_zero(self):
        shutil.copytree(self.data, self.work, dirs_exist_ok=True)
        crm = read(self.work, "crm.json")
        crm["people"].pop()
        crm["people"][0]["company_id"] = "absent"
        write(self.work, "crm.json", crm)

        result = command("check_data.py", self.work)

        self.assertIn("unknown company absent", result.stdout)
        self.assertIn("no CRM person for attendee " + MOSS, result.stdout)
        self.assertIn("no CRM person for " + MOSS, result.stdout)

    def test_checker_reports_errors_across_files_and_exits_one(self):
        (self.work / "notes.json").write_text("{")
        meetings = read(self.data, "calendar.json")["meetings"][:3]
        meetings[0]["date"] = "2026-02-30"
        meetings[1]["time"] = "25:30"
        meetings[2]["attendees"] = IRIS
        write(self.work, "calendar.json", {"owner": ME, "meetings": meetings})

        result = command("check_data.py", self.work, success=False)

        self.assertEqual(result.returncode, 1)
        for issue in ["crm.json", "notes.json", "meetings[0]", "time must", "attendees must"]:
            self.assertIn(issue, result.stdout)

    def test_personal_wiki_and_feeds_use_configured_directory(self):
        (self.work / "wiki").mkdir()
        (self.work / "wiki" / "iris.md").write_text(f"---\nid: iris\nkind: person\ntitle: Iris\nemail: {IRIS}\n---\nHi")
        shutil.copytree(self.data, self.work, dirs_exist_ok=True)
        env = dict(os.environ, BRAIN_DATA_DIR=str(self.work), PYTHONPATH=str(ROOT / "feeds"))
        env.pop("WIKI_DIR", None)
        code = "import feeds, wiki; print(len(feeds.Brain().people), wiki.current().pages_of('all')[0]['page_id'])"

        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, env=env)

        self.assertEqual(result.stdout.strip(), "2 iris")

    def test_checker_finds_a_broken_optional_wiki_page(self):
        shutil.copytree(self.data, self.work, dirs_exist_ok=True)
        (self.work / "wiki").mkdir()
        (self.work / "wiki" / "broken.md").write_text("# Missing the page details")

        result = command("check_data.py", self.work, success=False)

        self.assertEqual(result.returncode, 1)
        self.assertIn("broken.md", result.stdout)

    def test_meeting_duration_crossing_daylight_saving_time(self):
        shutil.copytree(self.data, self.work, dirs_exist_ok=True)
        calendar = read(self.work, "calendar.json")
        row = dict(calendar["meetings"][0], date="2026-03-29", time="00:30", minutes=120)
        write(self.work, "calendar.json", {"owner": ME, "meetings": [row]})

        with patch.object(feeds, "DATA_DIR", self.work):
            meeting = feeds.Brain(date(2026, 3, 29), ZoneInfo("Europe/London")).meetings_in("today")[0]

        self.assertEqual(meeting["end"], "2026-03-29T03:30:00+01:00")

    def test_http_feeds_filter_and_join_real_dates(self):
        today = date(2026, 3, 5)
        brain = feeds.Brain
        with patch.object(feeds, "DATA_DIR", self.data), patch.object(feeds, "Brain", lambda: brain(today, timezone.utc)):
            with ThreadingHTTPServer(("127.0.0.1", 0), feeds.Handler) as server:
                threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

                def get(path):
                    with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}{path}", timeout=3) as response:
                        return json.load(response)

                try:
                    meetings = get("/calendar/attendees?window=next-7-days")
                    past = get("/calendar/meetings?window=last-30-days")
                    person = get("/crm/people/by-email?email=" + meetings[0]["email"])
                    company = get("/crm/companies/by-id?id=" + person["company_id"])
                    overdue = get("/notes/commitments?window=overdue")
                    upcoming = get("/notes/commitments?window=next-7-days")
                    incoming = get("/notes/commitments/owed-to-me?email=" + MOSS)
                    notes = get("/notes/notes/about?email=" + MOSS)
                    undated = get("/notes/commitments/i-owe?email=" + MOSS)
                finally:
                    server.shutdown()

        self.assertEqual([m["start"] for m in meetings], ["2026-03-05T16:15:00+00:00"])
        self.assertEqual([m["title"] for m in past], ["Weekly design review"])
        self.assertEqual(company["name"], "Aldermere Works")
        self.assertEqual([c["due"] for c in overdue], ["2026-03-04"])
        self.assertEqual([c["due"] for c in upcoming], ["2026-03-04", "2026-03-11"])
        self.assertEqual([c["due"] for c in incoming], ["2026-03-11"])
        self.assertEqual([n["date"] for n in notes], ["2026-03-05", "2026-03-03"])
        self.assertEqual([(c["due"], c["overdue"]) for c in undated], [("", False)])

    def test_empty_orbital_answer_works_for_personal_data(self):
        for args in [["smoke.py", "--mine"], ["smoke.py"]]:
            stdout = io.StringIO()
            with patch.object(sys, "argv", args), patch.object(smoke, "Mcp") as mcp, \
                    patch.object(smoke, "wait_for_answer", return_value=[]), contextlib.redirect_stdout(stdout):
                mcp.return_value.start.return_value = {"serverInfo": {"name": "test", "version": "1"}}
                mcp.return_value.request.return_value = {"tools": []}

                if "--mine" in args:
                    smoke.main()
                    self.assertIn("OK: Orbital answered", stdout.getvalue())
                else:
                    with self.assertRaisesRegex(SystemExit, "did not join"):
                        smoke.main()

    def test_smoke_prints_email_and_undated_promise_for_partial_join(self):
        row = {"email": IRIS, "meeting": "Review", "start": "2026-03-02T09:00:00Z",
               "iOwe": [{"id": "k-1", "text": "Send the draft", "due": "", "overdue": False}]}
        stdout = io.StringIO()

        with contextlib.redirect_stdout(stdout):
            joined, _ = smoke.print_answer([row])

        self.assertFalse(joined)
        self.assertIn(IRIS, stdout.getvalue())
        self.assertIn("  - Send the draft\n", stdout.getvalue())
