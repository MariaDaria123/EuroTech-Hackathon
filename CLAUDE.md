# Claude Instructions

We are building a HealthTech hackathon project.

## Rules

- Build simple, working features.
- Do not add unnecessary dependencies.
- Do not make medical diagnosis claims.
- Use deterministic safety rules for high-risk health cases.
- Prefer mock data first, then real data.
- Keep files small and readable.
- Add tests for important logic.

## Stack

Frontend: Next.js, TypeScript, Tailwind, shadcn/ui.
Backend: FastAPI, Python.
Data: CSV/JSON, pandas scripts.
AI: Claude for explanations, summarization, and coding assistance.

## Repo Layout

- apps/web: frontend
- apps/api: backend
- packages/shared: shared types and schemas
- data: raw, processed, and synthetic datasets
- docs: product, pitch, architecture, judging material
- prompts: reusable AI prompts
- scripts: data and evaluation scripts
- assets: screenshots, logo, visual materials

## Current Priority

Build one polished demo flow end to end.