"""Shared file handling for local imports. Each feed is replaced as a whole."""
import hashlib
import json
import os
import re
import sys
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile

# In Markdown, punctuation such as a backtick or a bold marker can surround an address.
EMAIL = re.compile(r"[\w]+(?:[.!#$%&'*+/=?^`{|}~-]+[\w]+)*@[\w-]+(?:\.[\w-]+)+")
ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def iso_day(value):
    if not isinstance(value, str) or not ISO_DAY.fullmatch(value):
        raise ValueError("expected YYYY-MM-DD")
    return date.fromisoformat(value)


def owner_email(value):
    value = value.strip().lower()
    if not EMAIL.fullmatch(value):
        raise ValueError("--me must be an email address")
    return value


def record_id(prefix, *parts):
    key = json.dumps(parts, ensure_ascii=False).encode("utf-8")
    return prefix + "-" + hashlib.sha256(key).hexdigest()[:24]


def write_feed(folder, filename, data):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = None
    try:
        with NamedTemporaryFile(dir=folder, mode="w", encoding="utf-8", delete=False) as output:
            path = Path(output.name)
            json.dump(data, output, ensure_ascii=False, indent=2, allow_nan=False)
            output.write("\n")
        os.replace(path, folder / filename)
    finally:
        if path is not None:
            path.unlink(missing_ok=True)


def report(message):
    print(message, file=sys.stderr)
