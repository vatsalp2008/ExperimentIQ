# ExperimentIQ dashboard

React 19 + TypeScript (Vite, Tailwind, Zustand, Recharts). It talks to the FastAPI
backend at `http://localhost:8000`; set `VITE_API_BASE` to point it elsewhere.

From the repo root:

```bash
make api                # terminal A: the backend
make dashboard-install  # once
make dashboard          # terminal B: http://localhost:5173
```

| Path | What it holds |
|---|---|
| `src/panels/` | One file per tab |
| `src/components/` | Cards, stats, badges, shared chart styling |
| `src/lib/api.ts` | Typed API client |
| `src/lib/store.ts` | Selected experiment and its results |
| `src/lib/theme.ts` | Chart colors and status styles |
| `tests/` | What is checked in a real browser |

`npm run build` type-checks and builds; `npm run lint` runs oxlint.

## Tests

```bash
make dashboard-test
```

Playwright builds the dashboard and operates it in Chromium. It starts an API of its own
with a small temporary warehouse ([tests/backend.py](tests/backend.py)), so it never
touches your data, and your own API and dashboard can keep running. A test also fails if
the page reports an error or a warning. To see what the browser did in a failed test:
`npx playwright show-trace test-results/<test>/trace.zip`.
