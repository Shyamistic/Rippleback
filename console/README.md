# console

Vite + TypeScript operator console. W00 ships the stub; the views are W15 (v0) and W21 (v1).

```bash
cd console
npm install     # not run yet in this repository; no lockfile is committed until W15
npm run dev     # http://localhost:5173, proxying /api and /stream to the gateway on 8080
npm run build   # tsc --noEmit then vite build
```

Rules for this package:

- Every number shown comes from the gateway: the event stream or the REST endpoints
  `/incidents`, `/incidents/{id}/graph`, `/preview`, `/approve`, `/receipt`, `/baselines/{id}`. The
  console never computes a stopwatch value, a damage count or a hash of its own, so it cannot
  disagree with the ledger.
- The CLI (`rb incidents`, `rb graph`, `rb preview`, `rb approve`, `rb receipt`, `rb verify`)
  mirrors every action here, because the browser is the thing most likely to fail during the finale.
- `npm install` has not been run, so no `package-lock.json` is committed yet. W15 commits one.
