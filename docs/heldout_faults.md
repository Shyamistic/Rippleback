# External fault-family guide

Agnibha's private fault repository is loaded only when `RB_HELDOUT_DIR` points to a directory outside this repository. The loader refuses repository paths and never mounts the directory into a system-under-test container.

Each family is one Python module. Copy `heldout_family_template.py`, set `FAMILY["name"]` to a private name, and implement `inject(spec, scenario)` using only the public `FaultScenario` and external injection surfaces. Keep the payload and labels in the private repository. The module may expose `FAMILY` metadata with `surfaces`, `parameters`, and `label_kinds`.

Run the loader before a rehearsal:

```powershell
$env:RB_HELDOUT_DIR = 'D:\private-rippleback-faults'
.\.venv\Scripts\python.exe -c "from harness.faults import load_heldout_families; print(sorted(load_heldout_families()))"
```

The monitor and the simulation process must not receive this directory. Reveal labels only after the run has stopped, then score the manifest with the normal harness scorer. Do not add the private modules, payloads, labels, or family names to this repository.

The simulation campaign measures repair outcome given the true root and the resulting ground-truth accounting. It does not measure detector recall, Docker network isolation, provider calls, or real bank and mail effects. Those require the later Docker-mode runner.
