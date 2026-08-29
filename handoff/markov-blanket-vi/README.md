# markov-blanket-economy — v_i estimator + two gap closures

Five stdlib-only Python modules, 48 passing tests, zero third-party dependencies.
Written 2026-08-29 in a remote cloud container with **no access to the vault**, so
every module is a self-contained drop-in: nothing here reads a path on your Mac
until you wire it up.

## Run it

```bash
cd handoff/markov-blanket-vi
python3 -m unittest discover -s . -p "test_*.py" -v   # 48 tests
python3 zero_model_call_check.py --self-test          # harness proves itself
```

## What each file is

| File | Closes | What it does |
|---|---|---|
| `vi_estimator.py` | the concentrated `v_i` gap | `estimate_v_i_detector()` — Method 3. Returns the `(p_act_given_fire, n_fires, status)` triple the design named. Never emits a dollar `v_i`. |
| `detector_fire_log.py` | Method 3's missing input | Append-only writer for `.detector-fire-history.jsonl`. Rows are a superset of the schema `SKILL.md` named. |
| `restorability.py` | Method 1 | Recovery-cost ceilings per protected asset; `dissolve_licensed()` with a hard irreplaceable veto. Machinery only — the 19-row table is yours to fill (see below). |
| `promotion_gate.py` | `CRYSTALLIZATION §5`'s 3/8 disagreement | The young-rule promotion bar (≥50 evals, 0 missed, <5% extra) that `verdict_for_silence()` does not encode. |
| `zero_model_call_check.py` | defect #9/#10 | The runnable zero-model-call harness the detector contract promised and no file implemented. |
| `worker_launch_fixed.sh` | the 2026-08-29 fleet failure | `claude -p` launcher with the two flags that were missing. |

## The one thing that matters most

`measured-zero` and `insufficient-n` both return `p = 0.0` and mean **opposite
things**. One is a ceiling established by observation and licenses DISSOLVE; the
other is absence of evidence and licenses nothing. That is why the status field
exists and why no code path here can emit a dollar figure.

The reframing this rests on is from `SKILL.md` §"v_i estimation": DISSOLVE needs
an **upper** bound on `v_i`; KEEP needs a **lower** one; `v_i = 0` is a floor and
never a ceiling. A *measured* `P(act|fire) = 0` is a ceiling, which is why
Method 3 makes DISSOLVE decidable without any incident-cost accounting.

## Integration — exact edits

**1. Emit fire history.** In `~/EdensGate/workspace/scripts/index_drift_check.py`,
at the line that writes `.index-drift-state.json`:

```python
from detector_fire_log import record_fire   # or sys.path.insert to this dir

record_fire(
    os.path.join(SCRIPTS_DIR, ".detector-fire-history.jsonl"),
    detector="index-drift",
    metric=missing_pct,        # the magnitude this detector already computes
    fired=bool(fired),
)
```

Do the same at each of the other detectors' state-writes. When a remediation
actually runs, call `record_remediation(path, detector, run_id)` — without it,
a metric drop is never scored as an act, by design.

**2. Consume it.** In `blanket_calculus_reestimate.py`'s `build_rows()`, for each
detector row:

```python
from vi_estimator import estimate_v_i_detector, vi_row_fields

est = estimate_v_i_detector(
    history, window_days=14, detector=detector_id,
    as_of=run_timestamp,               # inject it; this module never reads a clock
    held_by_policy=DETECTOR_HOLDS.get(detector_id, False),
)
row.update(vi_row_fields(est))
```

`DETECTOR_HOLDS` is a DECLARED-INPUT dict — the embedder/RAG hold is exactly
this case, and it makes those rows decidable immediately with no waiting.

**3. Method 1's table.** Get the real rule ids out of `icm-policy-gate.py`, then:

```bash
python3 -c "import restorability, json, sys; \
  print(json.dumps(restorability.build_stub_table(sys.stdin.read().split()), indent=2))" \
  < rule_ids.txt > restorability_table.json
```

Classify each row, then `validate_table(table, required_rule_ids=...)`. An
unfilled table **fails** validation — deliberately. A ceiling table that quietly
returned "bounded" for unclassified rules would be the `gap_claims.jsonl` INGEST
defect wearing a new hat.

**4. Guard the verdicts.** Wrap `verdict_for_silence()`'s output:

```python
from promotion_gate import guarded_verdict

verdict, reason = guarded_verdict(
    base_verdict, n_evals=..., n_missed=..., extra_rate=...,
    earliest_honest_recheck="2026-09-01", as_of=run_timestamp,
    human_override=rule_id in KEEP_OVERRIDES,
)
```

**5. Attest the detectors.** `python3 zero_model_call_check.py <detector.py> --log
scripts/.zero-model-call-attest.jsonl` — turns the contract's promise into a
logged `[VERIFIED-runtime]` row.

## Deliberately not built

- **The 19-row restorability table.** Needs `icm-policy-gate.py`, unreachable from
  the container this was written in. Fabricating rule ids was not an option.
- **Method 2 (realized-leak measurement).** `SKILL.md` already establishes the join
  is missing: `SCORED_CROSSINGS` has no `caught_ts`/`resolved_ts`, and
  `token-usage-ledger.jsonl` is per-day-per-tier — too coarse to attribute to one
  caught error. Deferred there, deferred here.
- **A dollar `v_i` under any status.** By construction, not by omission.
