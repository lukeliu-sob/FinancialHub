# ADR-001: Tech Stack, Dual-Mode Storage, and Cloud-Ready Deployment

- **Status:** Accepted
- **Date:** 2026-12-17
- **Deciders:** project-owner

## Context
FinancialHub starts as a personal project developed locally on Windows, but requires a resident backend to support real-time market updates and scheduled multi-source news/social ingestion in the cloud. The user is familiar with Vue and wants Python as the primary backend language.

## Decision
1. **Backend**: Python 3.11+ with **FastAPI** (async REST + WebSocket/SSE) and a logically separated **worker** entry point (`backend/worker/`) for scheduled/streaming ingestion.
2. **Frontend**: **Vue 3 + TypeScript + Vite + Tailwind CSS + ECharts / Lightweight Charts**, supporting `Beginner View` (default) and `Pro View`.
3. **Database Abstraction**: **SQLAlchemy 2.0 (Async) + Alembic** migrations.
   - Local dev default: `sqlite+aiosqlite` (zero-setup single file).
   - Cloud deployment: `postgresql+asyncpg` (with optional TimescaleDB extension) via `DATABASE_URL`.
4. **Hosting & Packaging**:
   - GitHub hosts source code, `spec/`, and CI gates (never `.env` secrets).
   - Because GitHub Pages only serves static assets and cannot run a resident backend or protect API keys, cloud deployment targets a Docker Compose host (e.g., low-cost Linux VPS or PaaS container + managed Postgres).

## Consequences
- Zero vendor lock-in; identical codebase runs locally without Docker and in the cloud with Docker Compose.
- Requires keeping SQL queries dialect-neutral (via SQLAlchemy Core/ORM) so SQLite and PostgreSQL behave consistently.
