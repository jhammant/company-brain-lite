---
id: company/halden-freight
title: Halden Freight
kind: company
subject: Halden Freight
company_id: c-02
generated_day: -1
model: template (scripts/make_wiki.py), standing in for an LLM
version: 1
sources:
  - label: S1
    type: crm
    ref: crm/companies/c-02
  - label: S2
    type: crm
    ref: crm/people/p-04
  - label: S3
    type: crm
    ref: crm/people/p-05
  - label: S4
    type: meeting
    ref: calendar/meetings/m-12
  - label: S5
    type: meeting
    ref: calendar/meetings/m-10
  - label: S6
    type: meeting
    ref: calendar/meetings/m-01
  - label: S7
    type: note
    ref: notes/notes/n-01
  - label: S8
    type: note
    ref: notes/notes/n-12
  - label: S9
    type: commitment
    ref: notes/commitments/k-01
  - label: S10
    type: commitment
    ref: notes/commitments/k-02
  - label: S11
    type: commitment
    ref: notes/commitments/k-03
  - label: S12
    type: commitment
    ref: notes/commitments/k-22
---

# Halden Freight

Halden Freight is a customer in logistics. Sam Rivera looks after the account [S1].

## People

- Priya Natarajan, Head of Operations, Rotterdam [S2]
- Owen Hart, Data Engineer, Rotterdam [S3]

## Meetings

- Halden Freight: expansion to the Antwerp hub: Sizing, timeline, who runs it at their end. [S4]
- Halden pipeline incident follow-up: What broke, how long it took to notice, what changes. [S5]
- Halden Freight quarterly review: Usage last quarter, the Antwerp hub, support tickets. [S6]

## What we have learned

- The Antwerp hub opens next spring and they want the same dashboards there. Priya owns the budget. [S7]
- Their pipeline failed on a schema change at their end. Our alerting caught it after two hours; they want it under thirty minutes. [S8]

## Open between us

- Sam owes Priya: Send the Antwerp hub sizing estimate [S9]
- Sam owes Owen: Share the pipeline alerting runbook [S10]
- Priya owes Sam: Confirm the Antwerp go-live date [S11]
- Sam owes Priya: Book a site visit to Rotterdam [S12]
