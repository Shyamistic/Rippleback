# E4-X exhaustive closure check

E4-X uses deterministic enumeration, so no random seed or network access is required. The quick bound covers one root, up to two tasks, one record, two fields, two events, and all nine event kinds in `closure_spec.md`; `make check` runs this mode. The full bound raises the universe to three tasks, three records, two fields, and six events. The checker enumerates black-box commission behaviours by exhaustive changed-member assignments, computes the brute-force damage oracle, and checks soundness and field-name minimality.

The checker compares the merged closure engine with the independent `rb-verify` implementation, including rule, source, sequence, fault-only, and refinement attribution. Revision 1's omitted R5 and create/delete R4(b) rules are run as named ablations and find the omission and create counterexamples from theory section 10. Results are written to `paper/results/e4x.json`.

On the X12 Windows laptop, the quick run checked 9 logs and 52 behaviours in 0.003 seconds. The full run uses the same fixed enumeration and reports its measured runtime in `e4x.json`.
