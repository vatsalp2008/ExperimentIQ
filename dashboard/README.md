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

`npm run build` type-checks and builds; `npm run lint` runs oxlint.
