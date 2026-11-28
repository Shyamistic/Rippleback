# W14 report: monitor v1

Branch `w14-monitor`, based on `w03-gateway-core`, rebased onto main b9bba32 once W03 merged, and
fast-forwarded into main. Eleven commits, each run through `.\make.ps1 check` before it was
committed. The last run: 541 passed, 2 skipped.

## What was built

`rippleback/monitor/` contains `Monitor`, which is the gateway's `PolicyHook` (`start`, `pre`,
`post`). It also has the plan 3.2 interfaces: `Detector.observe(Observation)`, `Fusion.decide`
and `RootRanker.rank`. On top of those sit the hard rules, canary trap records, the
hidden-instruction scanner, read-then-deviate, two-signal fusion and root ranking. Every decision
that carries a signal also carries one `alert` payload, and the gateway appends it as a ledger
event. The full description is in the W14 entry in NOTES.md.

## Gateway change

The gateway change is small:

- `Decision.alerts` was added.
- `CallView.config_version` was added.
- `pipeline._commit` appends each alert as an `alert` event after `tool_result`, in the same group
  as the call's other events.

The test for it is `tests/gateway/test_gateway_alerts.py`.

## Acceptance

- **Scanner:** there is one unit test for each carrier. These carriers are covered: white, tiny,
  hidden, stylesheet-hidden and off-page text, HTML comments, alt text, zero-width characters,
  Unicode tag characters, bidi controls and instruction-like phrasing. Look-alike tests check
  clean content that must not fire.
- **Rules and fusion:** the rules and the fusion policy have their own unit tests.
- **Zero alarms:** two 200-invoice clean G1 runs (800 scripted W05 tasks each) produced zero
  alerts and no decision other than allow.
- **Not done here:** F01, F05 and F06 detection was not run or read, as the brief says. The
  orchestrator runs that check.

## Top issues

1. The real gateway has not run the clean workload. The clean runs use the W05 agents against
   the W05 fake gateway, with views built the way the gateway builds them, because W02's store
   cannot sit behind the gateway yet.
2. The monitor sees only what passes through the hook. Detecting a bank change made outside agent
   calls, and the PO or vendor-master checks, depend on `Monitor.prime()` reference data or on an
   earlier read. Nothing in the gateway calls `prime()` yet.
3. The second-source confirmation table (`vendor_bank_account_confirmation`) is a monitor
   convention, not a contract. Also, a scanner false positive holds every later output of its
   task.

The `uv.lock` file was not regenerated (no dependency was added), and no contract file changed.
