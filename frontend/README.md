# Frontend (Vue 3 + TypeScript + Vite)

Dark-theme dashboard for FinancialHub: Markets (Beginner / Pro View), News Hub and Watchlist.

| Command | What it does |
|---|---|
| `npm run dev` | Dev server on port 5173; proxies `/api` and `/health` to `http://127.0.0.1:8000` |
| `npm run build` | Type-check (`vue-tsc`) and production build |
| `npm test` | Vitest unit tests in `tests/` (pagination, Focus rotation, price-chart scales) |

Layout:

- `src/components/`: views and shared components (`NewsFeedList.vue` is the paginated news list, REQ-FH-029).
- `src/utils/`: pure helpers without API calls (`pagination.ts`, `chartScale.ts`), tested by Vitest.
- `src/services/apiClient.ts`: the only module that calls the backend.

The offline governance gate also checks component wiring and removed copy from Python (`tests/offline/unit/test_frontend_copy.py`).
