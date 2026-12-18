# 0001 — Record architecture decisions

- Status: accepted
- Date: 2026-12-18

## Context
This is a portfolio project: reviewers and interviewers will ask "why this and not that?". Decisions made while building get forgotten quickly, and the reasons matter more than the code.

## Decision
Every significant choice gets a short ADR in `docs/adr/NNNN-title.md` with: context → decision → consequences → alternatives considered. ADRs are immutable once accepted; a change of mind is a new ADR that supersedes the old one.

## Consequences
- A reader can follow the evolution of the design without reading the whole git log.
- Small overhead per decision (~10 minutes).

## Alternatives
- Decisions only in commit messages: hard to find, no alternatives section.
- One big design doc: goes stale, hides when a decision was made.
