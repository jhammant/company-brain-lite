# Local data

Put your exports in `exports/`. The importers write your company's data to
`data/mine/`. Git ignores both folders. The importers, checker and local
stack run on your machine. This repo does not upload your files. If you
connect a remote client, it can read the answers you ask for.

The feeds read three files. For a source you skip, use empty lists such as
`{"people":[],"companies":[]}` in `crm.json` or `{"notes":[],"commitments":[]}`
in `notes.json`. For an empty calendar, set `owner` to your email and
`meetings` to `[]` in `calendar.json`. Wiki pages go in `data/mine/wiki/`.

`make mine` mounts the data read-only. It sets `FEEDS_USER` to your user
and group IDs so the container can read the private files.
