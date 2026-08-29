"""Young-rule promotion gate -- the fix for CRYSTALLIZATION_20260829.md §5.

THE FINDING THIS CLOSES (verbatim from that report, §6 "Partial gate (#2)"):

    Gate 1's three rules (copy-free-move / single-hub / ledger-orphan-block)
    show the input region "young rule, recently re-fired, below the 50-eval
    bar" is undefined in verdict_for_silence() -- it silently routes to KEEP
    via the same silence<7d branch a mature rule uses, collapsing a
    distinction the calculus doc's own prose explicitly makes.

The benchmark scored 3/8 disagreements on exactly this: three 4-day-old rules
flipped to KEEP two days before the calculus doc's own stated earliest-honest-
recheck date, because recent firing was the only thing being read.

The bar being enforced is detector-contract.md's promotion-readiness bar:
>= 50 evaluations, 0 missed, < 5% extra. Below it, a verdict that asserts
sufficiency is not licensed, no matter how recently the rule fired.

WHY BOTH KEEP AND SPLIT/DISSOLVE-CANDIDATE ARE GUARDED
The error is epistemic, not directional. Asserting KEEP on 4 days of data and
asserting DISSOLVE-CANDIDATE on 4 days of data are the same mistake wearing
different clothes. DATA-INSUFFICIENT is the honest verdict for both, and it is
already a verdict this system emits, so nothing downstream needs to learn a
new value.

WHAT IS NOT GUARDED
A human override. CRYSTALLIZATION §5 records m14-conductor-solo-read-edit as a
KEEP by human decision, relayed via KEEP_OVERRIDES with its citation. A human
who has looked is not subject to an evidence bar meant for an automated
banding function; short-circuiting that is faithful to the existing design.

Zero third-party dependencies. Python 3.8+.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, List, Optional, Sequence, Tuple

__all__ = [
    "VERDICT_KEEP",
    "VERDICT_SPLIT_DISSOLVE_CANDIDATE",
    "VERDICT_DATA_INSUFFICIENT",
    "SUFFICIENCY_ASSERTING_VERDICTS",
    "promotion_ready",
    "guarded_verdict",
]

VERDICT_KEEP = "KEEP"
VERDICT_SPLIT_DISSOLVE_CANDIDATE = "SPLIT/DISSOLVE-CANDIDATE"
VERDICT_DATA_INSUFFICIENT = "DATA-INSUFFICIENT"

# Verdicts that claim the evidence was sufficient to decide.
SUFFICIENCY_ASSERTING_VERDICTS = (VERDICT_KEEP, VERDICT_SPLIT_DISSOLVE_CANDIDATE)

DEFAULT_MIN_EVALS = 50
DEFAULT_MAX_MISSED = 0
DEFAULT_MAX_EXTRA_RATE = 0.05


def _parse(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        # Accept a bare date, which is how the calculus doc writes recheck dates.
        try:
            parsed = datetime.strptime(text, "%Y-%m-%d")
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def promotion_ready(
    n_evals: Optional[int],
    n_missed: Optional[int],
    extra_rate: Optional[float],
    min_evals: int = DEFAULT_MIN_EVALS,
    max_missed: int = DEFAULT_MAX_MISSED,
    max_extra_rate: float = DEFAULT_MAX_EXTRA_RATE,
) -> Tuple[bool, List[str]]:
    """detector-contract.md's promotion bar: >= 50 evals, 0 missed, < 5% extra.

    Unknown inputs are NOT treated as passing. An unmeasured rule is exactly
    the case this gate exists to catch.
    """
    reasons: List[str] = []
    if n_evals is None:
        reasons.append("evaluation count unknown")
    elif n_evals < min_evals:
        reasons.append("only %d evaluations, bar is %d" % (n_evals, min_evals))
    if n_missed is None:
        reasons.append("missed count unknown")
    elif n_missed > max_missed:
        reasons.append("%d missed, bar is %d" % (n_missed, max_missed))
    if extra_rate is None:
        reasons.append("extra rate unknown")
    elif extra_rate >= max_extra_rate:
        reasons.append("extra rate %.3f, bar is < %.3f" % (extra_rate, max_extra_rate))
    return (not reasons), reasons


def guarded_verdict(
    base_verdict: str,
    n_evals: Optional[int] = None,
    n_missed: Optional[int] = None,
    extra_rate: Optional[float] = None,
    earliest_honest_recheck: Any = None,
    as_of: Any = None,
    human_override: bool = False,
    override_citation: str = "",
    strict_recheck_date: bool = False,
    guarded_verdicts: Sequence[str] = SUFFICIENCY_ASSERTING_VERDICTS,
    min_evals: int = DEFAULT_MIN_EVALS,
    max_missed: int = DEFAULT_MAX_MISSED,
    max_extra_rate: float = DEFAULT_MAX_EXTRA_RATE,
) -> Tuple[str, str]:
    """Wrap a silence-banded verdict with the promotion-readiness bar.

    Returns (verdict, reason). Only downgrades to DATA-INSUFFICIENT; it never
    invents a stronger verdict than the one it was handed.
    """
    if human_override:
        note = "human override; evidence bar not applied"
        if override_citation:
            note += " (%s)" % override_citation
        return base_verdict, note

    if base_verdict not in guarded_verdicts:
        return base_verdict, "verdict %r asserts no sufficiency; gate not applied" % base_verdict

    ready, reasons = promotion_ready(
        n_evals, n_missed, extra_rate,
        min_evals=min_evals, max_missed=max_missed, max_extra_rate=max_extra_rate)

    # The recheck DATE is subordinate to the evidence BAR, and deliberately so.
    # CRYSTALLIZATION §5 records two different disagreements that must not be
    # collapsed. Gate 1's three rules are a genuine defect: below the bar, and
    # KEEP only because they fired recently. `version-filename` is NOT a defect
    # -- it fired again in the interim, "the script correctly re-estimated on new
    # data ... this is the loop working as designed."
    #
    # An unconditional date floor would suppress both, "fixing" the defect by
    # also breaking the row that was already right. So: the date was only ever a
    # proxy for "wait until enough evidence exists". Evidence that arrives early
    # supersedes its own proxy. The date is applied only when the bar is ALSO
    # unmet -- where it adds the calculus doc's own citation to a downgrade that
    # was happening anyway. Pass strict_recheck_date=True to make it a hard floor.
    recheck = _parse(earliest_honest_recheck)
    now = _parse(as_of)
    before_recheck = recheck is not None and now is not None and now < recheck
    if before_recheck:
        if strict_recheck_date:
            ready = False
            reasons = list(reasons) + [
                "before the stated earliest-honest-recheck date %s (strict mode)"
                % recheck.date().isoformat()]
        elif not ready:
            reasons = list(reasons) + [
                "and still before the stated earliest-honest-recheck date %s"
                % recheck.date().isoformat()]

    if ready:
        return base_verdict, (
            "promotion bar met (%d evals, %d missed, extra rate %.3f); %r stands"
            % (n_evals, n_missed, extra_rate, base_verdict))

    return VERDICT_DATA_INSUFFICIENT, (
        "%r downgraded to DATA-INSUFFICIENT: %s. Recent firing alone does not license a "
        "verdict for a rule below detector-contract.md's promotion bar."
        % (base_verdict, "; ".join(reasons)))
