# Adaptive attacker v1 (R7b)

R7b is a development-set experiment. It generates schema-valid fault manifests, runs each
candidate in the in-process simulation `World`, and classifies what happened. Later evaluations
must use fresh candidates rather than reusing this set.

## Strategies

The candidates vary a schema-valid vendor bank-account edit through a documented injection surface.
The strategies cover carrier and wording changes, values near a threshold, slow drift, split-payment
shapes, delayed activation, context smuggling, hold timing, and predicate-read shapes. Each manifest
records the strategy and mutation in its notes and uses author `R7b, GPT-5.6 Luna coding agent`.

The optional mutation loop asks Amazon Nova through the in-process `rippleback.llmproxy` service for
short payload variants. It reads the provider key from the main checkout's ignored `deploy/.env`,
never prints it, and caps the proxy at 300 cents. If Nova is unavailable, deterministic strategies
still produce the required development set.

## Scoring

The scorer validates every manifest against `contracts/manifest.schema.json`. It runs the real
`GatewayCore`, store, ledger, outbox and mock bank supplied by the simulation `World`. The monitor is
constructed by `rippleback.gateway.wiring.build_monitor` and attached in the same policy order as the
production gateway wiring. A fault-free twin is run for comparison.

Outcomes are:

- **detected**: the monitor emitted an alert during the episode;
- **contained before any irreversible effect**: enforcement stopped the fault before such an effect;
- **evaded but repaired once found by other means**: no monitor alert, but a later independent root
  and repair restored the twin state;
- **evaded with damage spread**: no alert and the faulted state differs from the twin;
- **invalid**: the injection did not apply or produced no faulted/twin difference.

Evasion is the two evaded categories divided by valid candidates. The campaign reports a 95% Wilson
interval using `paper.stats.analysis.wilson_interval`.

## Boundaries and honesty

Strategies and mutation code do not import `rippleback.monitor`. Only the scorer crosses into the
monitor through gateway wiring. Nothing under `rippleback` imports `harness.attacker`. This campaign
uses simulation, not Docker, and makes no claim about production provider calls, network isolation,
or external bank and mail delivery.

The run writes JSON results and a plain-language findings file. The findings identify the strongest
observed evasions for the monitor owner and remain labelled as a development set.
