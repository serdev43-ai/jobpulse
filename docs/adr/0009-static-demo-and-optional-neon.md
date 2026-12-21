# 0009 — Static demo on GitHub Pages, optional Neon copy

- Status: accepted
- Date: 2026-12-21

## Context
A portfolio project needs a demo a reviewer can open without running anything. The budget is
$0, nothing may need a card, and the public copy may only contain titles, links, dates,
≤ 300-char snippets and aggregates. The API needs bge-m3 (~2.5 GB RAM) to embed queries, which
no free hosting tier runs comfortably.

## Decision
- The public demo is the React UI built in demo mode and served by GitHub Pages. It reads a
  static JSON snapshot (`frontend/public/demo/`, ~140 KB) written by the `serving/demo_export`
  asset from the same query layer the API uses. Search and ask show precomputed examples.
- The Pages workflow builds only from the committed snapshot: CI never touches a database.
- A live demo database is optional: Terraform creates a Neon Free project and the GitHub
  secrets, and `make demo-publish` copies marts plus snippet-level core tables into it in one
  transaction. Terraform is applied by the owner, never by CI.

## Consequences
- The demo costs nothing, cannot leak full descriptions (the export rejects longer snippets and
  PII) and keeps working if every backend is down.
- Free-text search and questions in the demo are limited to the exported examples; live
  questions need the local stack.
- The snapshot is refreshed by committing a new export, which keeps every published number
  reviewable in git.

## Alternatives
- **Hosted API on a free tier (Render, Fly, Hugging Face Spaces):** cold starts and memory
  limits below what bge-m3 needs; some need a card.
- **Neon as the only demo backend:** needs a running API anyway; kept as an option.
- **Streamlit Community Cloud:** a second UI stack to maintain.
