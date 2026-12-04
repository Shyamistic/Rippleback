# console

Vite + TypeScript operator console for the W15 recorded-run demo. It renders the network
swimlanes, ledger stopwatch, tainted damage graph, repair preview/approval, and receipt/head hash.
The console never derives a time, count, closure member or hash. It reads those values from the
console API contract in `../contracts/console_api.md`.

## Recorded run

Start the fixture-backed gateway fake in one terminal:

```powershell
npm run fake-server
```

It listens on `http://localhost:5176`, replays
`contracts/fixtures/events/incident_inc_0007.json`, and serves the matching receipt fixture. Start
the console in another terminal:

```powershell
npm run dev
```

Open `http://localhost:5175`. The Vite proxy sends REST requests under `/api` and the WebSocket
stream under `/stream` to the fake server. The stream replays the sixteen ledger events in sequence;
the default delay is 180 ms and can be changed with `RIPPLEBACK_REPLAY_DELAY_MS`.

The fake starts the repair preview in `awaiting_approval`, even though the recorded fixture contains
the completed repair history. Clicking **Approve repair** exercises the approval API and uses the
fixture's ledger verification timestamp. This keeps the demo deterministic while still exercising
the operator action.

## Commands and checks

```powershell
npm install
npm run test
npm run build
npm run rb -- incidents
npm run rb -- preview inc_0007
npm run rb -- approve inc_0007 --by operator
npm run rb -- receipt inc_0007
npm run rb -- verify inc_0007
```

`rb verify` fetches and prints the receipt head. Cryptographic bundle verification remains the
separate `rb-verify` command from `contracts/bundle.md`.

`npm install` is required and `package-lock.json` is committed. Local development and test servers
use only ports 5175 (Vite), 5176 (recorded API/stream) and 5177 (preview).

## Console v1 (R6)

Live views: alert and root, incident timeline, network swimlanes, damage graph, containment state with
quarantine, release and fence-and-plan controls, repair preview with approval, repair progress, stopwatch,
receipt, the eight `rb-verify` checks, and the executed three-way comparison of Rippleback, B1 and B2.

    python -m rippleback.console_api        # API on 127.0.0.1:8100, simulation backend
    RB_CONSOLE_STATIC_DIR=console/dist ...  # after the console is built, the API serves it too
    RIPPLEBACK_CONSOLE_API=http://127.0.0.1:18630 RIPPLEBACK_CONSOLE_VITE_PORT=5180   # for the Vite dev server
    node scripts/screens.mjs                # screenshots of each step (needs Edge or Chrome)

`RB_CONSOLE_BACKEND=gateway` with `RB_CONSOLE_CONTROL_URL` and `RB_CONTROL_TOKEN` shows the real stack.
The banner at the top of the page says which backend answers; in the simulation it says so. The v0
recorded-run server (`npm run fake-server`) still works for the recorded incident.
