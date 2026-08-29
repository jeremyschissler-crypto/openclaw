"""Method 1 -- recovery-cost ceiling per protected asset (policy gates).

From `markov-blanket-economy/SKILL.md` §"v_i estimation (2026-08-29)":

    The ceiling on v_i is bounded *iff the asset is restorable* -- git-tracked
    files (restore = `git checkout`), snapshot-backed files: bounded;
    corpus/conversations/ and other IRREPLACEABLE assets: v_bar_i = inf,
    meaning DISSOLVE can never be licensed by cost calculus for rules
    protecting them -- a decidable outcome, not a judgment call.
    Computable TODAY, zero new instrumentation: a static per-rule table
    (rule_id -> protected asset -> restorability class -> ceiling formula)
    over the 19 rules in icm-policy-gate.py.

WHAT IS AND IS NOT IN THIS FILE
The machinery is here and tested. The 19-row table is NOT, and is not guessed
at: this module was written without access to icm-policy-gate.py, so inventing
rule_ids would be precisely the "relay is not verification" failure the
crystallization report calls out at §2. `build_stub_table()` takes the real
rule ids as input and emits an all-UNCLASSIFIED table to fill in one local
pass. `validate_table()` then FAILS on any rule left unclassified or missing.

That failure mode is deliberate. The walk-test's standing cautionary example
is the metabolism skill's gap_claims.jsonl INGEST gate, whose declared input
has never once existed so the gate always vacuously passes. A ceiling table
that silently returned "bounded" for rules nobody classified would be the
same defect. Here, unclassified is loud.

Detector-contract declarations:
  layer            : machine (gate rules protecting on-disk assets)
  inputs           : the restorability table JSON; explicit path, no globs
  signal           : v_bar_i, float ceiling in USD or math.inf; class, closed enum
  error target     : numerator = rules with a licensed ceiling;
                     denominator = rules in the gate's own rule table
  zero-model-call  : yes -- stdlib only. Runnable proof: zero_model_call_check.py
  report-only      : yes -- returns a licence decision; performs no dissolve
  log destination  : caller's ledger row

Zero third-party dependencies. Python 3.8+.
"""

from __future__ import annotations

import json
import math
import os
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

__all__ = [
    "CLASS_GIT_TRACKED",
    "CLASS_SNAPSHOT_BACKED",
    "CLASS_REGENERABLE",
    "CLASS_IRREPLACEABLE",
    "CLASS_UNCLASSIFIED",
    "ALL_CLASSES",
    "BOUNDED_CLASSES",
    "ceiling_for",
    "build_stub_table",
    "validate_table",
    "load_table",
    "dissolve_licensed",
]

CLASS_GIT_TRACKED = "git-tracked"
CLASS_SNAPSHOT_BACKED = "snapshot-backed"
CLASS_REGENERABLE = "regenerable"
CLASS_IRREPLACEABLE = "irreplaceable"
CLASS_UNCLASSIFIED = "unclassified"

ALL_CLASSES = (
    CLASS_GIT_TRACKED,
    CLASS_SNAPSHOT_BACKED,
    CLASS_REGENERABLE,
    CLASS_IRREPLACEABLE,
    CLASS_UNCLASSIFIED,
)

BOUNDED_CLASSES = (CLASS_GIT_TRACKED, CLASS_SNAPSHOT_BACKED, CLASS_REGENERABLE)

# Default recovery-cost ceilings in USD, per restorability class. These are
# DECLARED-INPUT assumptions, not measurements, and are labelled as such in
# every row this module produces. Override per-rule via "recovery_cost_usd".
DEFAULT_CEILINGS_USD = {
    CLASS_GIT_TRACKED: 0.50,       # restore = one `git checkout`, seconds of operator time
    CLASS_SNAPSHOT_BACKED: 5.00,   # locate + restore from a snapshot, minutes
    CLASS_REGENERABLE: 25.00,      # re-run a build/index/embed pass
}


def ceiling_for(entry: Dict[str, Any]) -> Tuple[Optional[float], str]:
    """Return (v_bar_i, reason) for one table row.

    inf  -> irreplaceable; DISSOLVE can never be licensed by cost calculus.
    None -> unclassified; this module refuses to supply a ceiling at all.
    """
    klass = entry.get("restorability_class")
    if klass == CLASS_IRREPLACEABLE:
        return math.inf, (
            "asset is irreplaceable (%s): v_bar_i = inf, so DISSOLVE is never "
            "licensed by cost calculus for this rule." % entry.get("protected_asset", "?")
        )
    if klass == CLASS_UNCLASSIFIED or klass is None:
        return None, (
            "rule %r has no restorability class; no ceiling is licensed. Classify it "
            "before asking whether its boundary can dissolve." % entry.get("rule_id", "?")
        )
    if klass not in BOUNDED_CLASSES:
        return None, "unknown restorability_class %r" % (klass,)
    override = entry.get("recovery_cost_usd")
    if override is not None:
        if not isinstance(override, (int, float)) or isinstance(override, bool):
            raise ValueError("recovery_cost_usd must be a number for %r" % entry.get("rule_id"))
        if override < 0:
            raise ValueError("recovery_cost_usd must not be negative")
        return float(override), "explicit per-rule recovery cost [DECLARED]"
    return DEFAULT_CEILINGS_USD[klass], (
        "class default for %s [DECLARED-INPUT assumption, not measured]" % klass
    )


def build_stub_table(rule_ids: Iterable[str]) -> List[Dict[str, Any]]:
    """Emit an all-UNCLASSIFIED table for the given real rule ids.

    Sorted for deterministic output (the prompt-cache / stable-diff rule).
    """
    seen = []
    for rule_id in rule_ids:
        text = str(rule_id).strip()
        if text and text not in seen:
            seen.append(text)
    return [
        {
            "rule_id": rule_id,
            "protected_asset": "",
            "restorability_class": CLASS_UNCLASSIFIED,
            "recovery_cost_usd": None,
            "notes": "",
        }
        for rule_id in sorted(seen)
    ]


def validate_table(
    table: Sequence[Dict[str, Any]],
    required_rule_ids: Optional[Sequence[str]] = None,
) -> Tuple[bool, List[str]]:
    """Return (ok, problems). Loud on anything that would vacuously pass."""
    problems: List[str] = []
    seen = set()
    for index, entry in enumerate(table):
        if not isinstance(entry, dict):
            problems.append("row %d is not an object" % index)
            continue
        rule_id = entry.get("rule_id")
        if not isinstance(rule_id, str) or not rule_id.strip():
            problems.append("row %d has no rule_id" % index)
            continue
        if rule_id in seen:
            problems.append("duplicate rule_id %r" % rule_id)
        seen.add(rule_id)
        klass = entry.get("restorability_class")
        if klass not in ALL_CLASSES:
            problems.append("rule %r has invalid restorability_class %r" % (rule_id, klass))
        elif klass == CLASS_UNCLASSIFIED:
            problems.append("rule %r is still unclassified" % rule_id)
        elif klass != CLASS_IRREPLACEABLE and not str(entry.get("protected_asset", "")).strip():
            problems.append("rule %r names no protected_asset" % rule_id)
    if required_rule_ids is not None:
        for rule_id in required_rule_ids:
            if rule_id not in seen:
                problems.append("rule %r is in the gate but missing from the table" % rule_id)
    return (not problems), problems


def load_table(path: str) -> List[Dict[str, Any]]:
    if not os.path.exists(path):
        raise FileNotFoundError("restorability table not found: %s" % path)
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict) and "rules" in data:
        data = data["rules"]
    if not isinstance(data, list):
        raise ValueError("restorability table must be a JSON list, or an object with 'rules'")
    return data


def dissolve_licensed(
    r_i: float,
    c_i: float,
    v_bar_i: Optional[float],
    m_B: float,
) -> Tuple[bool, Optional[float], str]:
    """Is DISSOLVE licensed, using the CEILING on v_i?

    L(B) = r_i * (c_i - v_i) + m(B), and DISSOLVE needs L(B) > 0 to hold
    robustly. Substituting the ceiling v_bar_i is the worst case for DISSOLVE:
    if L(B) > 0 even when the boundary is worth the most it could possibly be
    worth, the conclusion is safe. Returns (licensed, L_bound, reason).

    Two cases never reach the arithmetic:

      irreplaceable  A hard veto, checked first. Not merely because
                     r_i*(c_i - inf) = -inf, but because when r_i == 0 that
                     product is 0 * inf = nan in IEEE terms, and a nan would
                     compare false and read as a quiet "not licensed" for the
                     right answer by the wrong route. The veto is explicit.

      unclassified   Refuse. No ceiling was ever licensed for this rule.
    """
    if v_bar_i is None:
        return False, None, (
            "no ceiling licensed for this rule (unclassified asset); DISSOLVE cannot "
            "be evaluated, which is not the same as DISSOLVE being denied."
        )
    if math.isinf(v_bar_i):
        return False, None, (
            "asset is irreplaceable (v_bar_i = inf): DISSOLVE is never licensed by cost "
            "calculus, independent of r_i, c_i and m(B)."
        )
    for name, value in (("r_i", r_i), ("c_i", c_i), ("m_B", m_B)):
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError("%s must be a number" % name)
        if math.isnan(value):
            raise ValueError("%s must not be NaN" % name)
    l_bound = r_i * (c_i - v_bar_i) + m_B
    if r_i == 0:
        return (l_bound > 0), l_bound, (
            "r_i = 0, so L(B) rests entirely on m(B) = %.6g. The calculus doc's §8 "
            "insurance-asymmetry finding applies: a near-zero fire rate alone does not "
            "license DISSOLVE. Treat this as a candidacy signal, not a decision."
            % m_B
        )
    return (l_bound > 0), l_bound, (
        "L(B) upper-bounded at %.6g using v_bar_i = %.6g over r_i = %.6g fires."
        % (l_bound, v_bar_i, r_i)
    )
