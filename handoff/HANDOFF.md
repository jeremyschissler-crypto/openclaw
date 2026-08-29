# Handoff — 2026-08-29 remote session

**Read this first, then `markov-blanket-vi/README.md`.** Everything below was
produced in a *remote cloud container*, not on the Mac. That constraint shaped
what could be done and is the first thing to understand.

---

## 0. Three findings that change what you should do next

### (a) You may be waiting for the wrong reset

From the usage panel captured this session:

| Meter | Reading | Resets |
|---|---|---|
| 5-hour limit | **6%** | in ~1h33m |
| Weekly · all models | **99%** | **Mon 4:00 PM** |
| Weekly · Fable | **44%** | Mon 4:00 PM |
| Usage credits | $104.67 of $125.00 | — |

The 5-hour bucket is nearly empty and is **not** what is blocking anything. The
wall is the **weekly all-models cap at 99%, which does not clear until Monday
4:00 PM**. Waiting two hours buys nothing on that account.

What *is* available until Monday: **Fable, with 56% headroom on a pool that caps
independently**, and **$20.33 of credits**. This is consistent with the one model
call that succeeded on 2026-08-29 — the genuine Fable pass documented at
`SKILL.md:166-171` (13,909 bytes, exit 0) — while the haiku fleet produced nothing.

`cross_account_headroom.py` already models the Fable pool separately. This is the
case it was built to catch; the routing conclusion is "Fable or credits, until
Monday."

### (b) The accounts are not blocked from sharing a workspace

The premise that they cannot is wrong, and the correction is in your favor.

What is split is the **config directory** (`~/.claude` vs `~/.claude-business`) —
auth, settings, and skills. The **working directory is independent of it**. Either
account can `cd` into the same vault and operate on the same files; they differ
only in which skill tree and which rate pool they carry.

To stop maintaining two copies of a skill, symlink it — the same device your own
`CLAUDE.md` already mandates for `AGENTS.md` / `CLAUDE.md` siblings:

```bash
ln -s ~/.claude-business/skills/markov-blanket-economy \
      ~/.claude/skills/markov-blanket-economy
```

One source of truth, one git history, both accounts see it.

### (c) The fleet failure was two missing flags, not a model or account problem

Worker 1's raw output showed it **asking for approval on read-only git commands**
with nobody there to answer — `-p` (print mode) has no interactive approver. The
other three could not read outside the directory they were launched from.

Both flags were verified against `claude --help` in this session:

- `--add-dir <dirs...>` — tool access is scoped to the launch directory unless
  widened. Every vault path outside it reads as inaccessible.
- `--permission-mode <acceptEdits|auto|bypassPermissions|manual|dontAsk|plan>` —
  without it a prompt is raised, and in `-p` it blocks.

A working launcher is at `markov-blanket-vi/worker_launch_fixed.sh`. It pairs
`--permission-mode acceptEdits` with an explicit `--allowedTools` allowlist rather
than `--dangerously-skip-permissions`, which the CLI's own help recommends only
for sandboxes with no internet access.

The workers behaved correctly given the constraint — they reported the block
instead of inventing an answer. The dispatch was wrong, not the workers.

---

## 1. What this session could not do, and why

This container is a Linux VM (`hostname: vm`, `HOME=/root`). Verified absent:
`/Users`, `~/EdensGate`, `~/CoAlembic`, `~/.claude-business`. The only repository
on disk is a fresh clone of `openclaw`.

So none of this was possible here: running `blanket_calculus_reestimate.py`,
reading the 122-row ledger, reconciling the two lanes' git commits, resolving the
43-vs-45-vs-46 skill count, or counting anything on the Mac. **Those four queued
worker items remain open** and are local-only by nature.

Work was therefore restricted to what is **portable**: code and docs that apply
cleanly on the Mac later, with no dependency on machine state.

---

## 2. What was built

Three gaps, each named in your own documents as unbuilt, are now closed in code.

### Gap 1 — `v_i` has no licensed estimator *(the concentrated one)*

`CRYSTALLIZATION_20260829.md:176` — *"the single cause behind why the fraction
isn't higher"*: `v_i` is unpriced, so DISSOLVE's final call (rule #6) and L3's
real non-bound total (rule #9) both stay undecidable. `SKILL.md:162` marks the
design **"PROPOSED — not yet implemented"** and names the exact next step.

Built: `vi_estimator.py` + `detector_fire_log.py`.

The load-bearing distinction: `measured-zero` and `insufficient-n` both return
`p = 0.0` and mean **opposite things** — a ceiling established by observation
versus absence of evidence. Conflating them would license DISSOLVE on silence.

Two correctness properties worth knowing about, because both are the difference
between a working estimator and a dangerous one:

- **Open windows are excluded from both numerator and denominator.** A fire whose
  W-day window has not closed has evidence still arriving. Counting it can only
  push `P` down, and down is the direction that licenses DISSOLVE. A detector
  must never be dissolved because its evidence had not finished arriving.
- **A metric drop alone is not an act.** It must coincide with a logged
  remediation run — the design's own falsifier guard against a drop that happened
  for an unrelated reason.

`measured-zero` also reports an exact one-sided 95% upper bound on `P`
(Clopper-Pearson with zero successes: `1 − α^(1/n)`), so the zero is quantified
rather than asserted. n=12 → P ≤ 0.221; n=50 → P ≤ 0.058.

**No code path emits a dollar `v_i` under any status.** The script's "never
fabricates one" invariant is preserved by construction, and a test asserts it.

### Gap 2 — `verdict_for_silence()` ignores the young-rule promotion bar

`CRYSTALLIZATION_20260829.md:245` scored this as 3 of 8 benchmark rows: Gate 1's
`copy-free-move` / `single-hub` / `ledger-orphan-block` flipped to KEEP on recency
alone, two days before the calculus doc's own stated earliest-honest-recheck date,
because the ≥50-eval / 0-missed / <5%-extra bar is not encoded anywhere.

Built: `promotion_gate.py`, with a regression test that replays those three rows.

Writing that test exposed a flaw in the first version of the gate. §5 records
**two** disagreements that must not be collapsed: Gate 1's three rules are a
genuine defect, but `version-filename` is explicitly *"not a bug — the loop
working as designed"* (it genuinely fired again). A blunt recheck-date floor
would have suppressed both — fixing the defect by breaking the row that was
already right. The date is now **subordinate to the evidence bar**: it was only
ever a proxy for "wait until enough evidence exists", and evidence arriving early
supersedes its own proxy. Both behaviors are asserted in tests.

Human overrides are never gated — the `m14-conductor-solo-read-edit` case.

### Gap 3 — the zero-model-call harness that was promised and never written

`CRYSTALLIZATION_20260829.md:261` files this as defect #9/#10: the contract
specifies *"a runnable test — subprocess, no network, no API key, exit 0 — not a
promise"*, and *"no file among the 15 reviewed actually runs it"*. The report is
explicit that the existing import-grep is **inspection, not verification**.

Built: `zero_model_call_check.py`. Three layers, one authoritative:

1. **Static** AST scan — advisory only, because that is exactly what was already
   judged insufficient. (`socket` is deliberately *not* flagged: stdlib imports it
   transitively, and flagging it would produce false accusations.)
2. **Environment** — every API-key-shaped and proxy variable stripped (54 of them
   in this container).
3. **Runtime, authoritative** — an injected `sitecustomize.py` makes AF_INET /
   AF_INET6 sockets, `create_connection`, and DNS raise, and the detector must
   exit 0.

The violation is written to a **marker file at the moment of the attempt**, before
the exception propagates. Exit code alone is not trusted: a detector wrapping its
network call in `except Exception: pass` would otherwise exit 0 and be certified
by the very harness meant to catch it. `--self-test` proves this against three
fixtures — clean, overtly dirty, and exception-swallowing — and all three behave
correctly.

Limit, stated plainly in the module: this verifies **an execution, not all
executions**. Run it on the detector's real invocation.

---

## 3. Verify it yourself

```bash
cd handoff/markov-blanket-vi
python3 -m unittest discover -s . -p "test_*.py" -v   # 48 tests, all passing
python3 zero_model_call_check.py --self-test          # harness proves it detects
```

Both were green at handoff. No third-party dependencies; Python 3.8+.

Two failures were found and fixed during the build, noted because they were real:
an 11-field NamedTuple silently broke the `(p, n, status)` return contract the
design specified (fixed with a true 3-tuple subclass), and two confidence-bound
constants had been written from memory rather than derived (recomputed).

---

## 4. Still open

| Item | Blocked on |
|---|---|
| The 19-row restorability table | `icm-policy-gate.py`'s real rule ids. Machinery and validator are done; ids were **not** invented. `build_stub_table()` takes them as input. |
| Method 2 (realized-leak) | Already deferred in `SKILL.md:196-199` — `SCORED_CROSSINGS` lacks `caught_ts`/`resolved_ts`, token ledger is per-day-per-tier. Unchanged. |
| Git reconciliation between the two lanes | Local-only. |
| Equations-vault registration gap | Local-only. |
| Skill count (43 vs 45 vs 46) | Local-only. Last direct count was **46** excluding `_pending`. |
| Dispatch log's 94%-unscored `outcome` | Local-only. |

## 5. File map

```
handoff/
  HANDOFF.md                       <- you are here
  markov-blanket-vi/
    README.md                      module guide + exact integration edits
    vi_estimator.py                Method 3 — the estimator (Gap 1)
    detector_fire_log.py           Method 3 — the instrumentation (Gap 1)
    restorability.py               Method 1 — ceilings + DISSOLVE licensing
    restorability_table.example.json  schema only; rule ids NOT fabricated
    promotion_gate.py              the §5 benchmark fix (Gap 2)
    zero_model_call_check.py       the promised harness (Gap 3)
    worker_launch_fixed.sh         the two missing flags
    test_vi_estimator.py           22 tests
    test_gates.py                  26 tests
```

**Note on location:** this lives in the `openclaw` fork only because the container
is ephemeral and pushing was the only way to make it durable. It is **not**
openclaw source. Move it into the vault and drop the branch once transferred.
