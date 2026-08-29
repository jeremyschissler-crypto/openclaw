"""estimate_v_i_detector -- Method 3 of the v_i estimator.

Implements the function named, specified, and left unbuilt in
`markov-blanket-economy/SKILL.md` §"v_i estimation (2026-08-29)":

    add `estimate_v_i_detector(history, window_days)` to
    blanket_calculus_reestimate.py returning (p_act_given_fire, n_fires,
    status in {measured-zero, insufficient-n, positive-needs-incident-cost,
    held-by-policy}), and write that status into each detector row
    **instead of** a dollar v_i -- preserving the script's existing
    "never fabricates one" invariant.

WHY THIS UNBLOCKS SIX RULES
CRYSTALLIZATION_20260829.md §3 found 1/10 core rules strictly DECIDABLE and
named one concentrated cause: v_i has no licensed estimator, so DISSOLVE's
final call (rule #6) and L3's real non-bound total (rule #9) stay undecidable.
The reframing in SKILL.md §"v_i estimation" is what makes progress possible
without solving the whole problem:

    DISSOLVE needs L(B) > 0 robustly, which needs an UPPER bound on v_i.
    KEEP needs L(B) < 0, which needs a LOWER bound.
    v_i = 0 is a floor, never a ceiling.

So a *measured* P(act|fire) = 0 is not "we assumed zero" -- it is a ceiling
established by observation, and it licenses DISSOLVE. That is the whole point
of this module, and it is why `measured-zero` and `insufficient-n` must never
be conflated: they return the same number (0.0) and mean opposite things.

THE RETURN TYPE
The design named a 3-tuple. `ViEstimate` is a NamedTuple whose first three
fields are exactly (p_act_given_fire, n_fires, status), so

    p, n, status = estimate_v_i_detector(history, window_days=14, as_of=...)

works precisely as specified. Later fields carry the evidence that makes the
status auditable and are ignorable by callers that only want the triple.

Detector-contract declarations (references/detector-contract.md):
  layer            : cross-cutting (estimator over instrumentation output)
  inputs           : rows from detector_fire_log.py; explicit, no globs
  signal           : p_act_given_fire, float in [0.0, 1.0]; status, closed enum
  error target     : numerator = fires followed by a qualifying remediation
                     within W; denominator = fires whose W-window has closed
  zero-model-call  : yes -- stdlib only. Runnable proof: zero_model_call_check.py
  report-only      : yes -- returns a status; writes nothing, decides nothing
  log destination  : caller's ledger row (see `vi_row_fields`)

Zero third-party dependencies. Python 3.8+.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence

__all__ = [
    "STATUS_MEASURED_ZERO",
    "STATUS_INSUFFICIENT_N",
    "STATUS_POSITIVE_NEEDS_INCIDENT_COST",
    "STATUS_HELD_BY_POLICY",
    "ALL_STATUSES",
    "ViEstimate",
    "parse_ts",
    "zero_success_upper_bound",
    "estimate_v_i_detector",
    "vi_row_fields",
]

# --- the closed status enum the design specified -----------------------------

STATUS_MEASURED_ZERO = "measured-zero"
STATUS_INSUFFICIENT_N = "insufficient-n"
STATUS_POSITIVE_NEEDS_INCIDENT_COST = "positive-needs-incident-cost"
STATUS_HELD_BY_POLICY = "held-by-policy"

ALL_STATUSES = (
    STATUS_MEASURED_ZERO,
    STATUS_INSUFFICIENT_N,
    STATUS_POSITIVE_NEEDS_INCIDENT_COST,
    STATUS_HELD_BY_POLICY,
)

# Statuses under which a DISSOLVE decision is licensed by this estimator.
# `measured-zero` : v_i ceiling established by observation.
# `held-by-policy`: P(act|fire) = 0 by declaration; a detector nobody is
#                   allowed to act on cannot produce value by acting.
# Neither `insufficient-n` nor `positive-needs-incident-cost` licenses
# anything -- they are explicit refusals.
DISSOLVE_LICENSING_STATUSES = (STATUS_MEASURED_ZERO, STATUS_HELD_BY_POLICY)


class ViEstimate(tuple):
    """Result of estimate_v_i_detector.

    This IS a 3-tuple. The design named the return type as
    (p_act_given_fire, n_fires, status), so `p, n, status = estimate(...)`
    must keep working; a NamedTuple with audit fields appended would silently
    break that contract, since NamedTuple unpacks all of its fields. Hence a
    tuple subclass of length 3 that carries the audit trail as attributes:
    the named contract is exact, and the evidence is still reachable.
    """

    def __new__(
        cls,
        p_act_given_fire,
        n_fires,
        status,
        n_acts=0,
        n_fires_window_open=0,
        p_upper_bound_95=None,
        window_days=0,
        as_of="",
        detector="",
        licenses_dissolve=False,
        note="",
    ):
        if status not in ALL_STATUSES:
            raise ValueError("status must be one of %r, got %r" % (ALL_STATUSES, status))
        self = tuple.__new__(cls, (float(p_act_given_fire), int(n_fires), str(status)))
        self.n_acts = int(n_acts)
        self.n_fires_window_open = int(n_fires_window_open)
        self.p_upper_bound_95 = p_upper_bound_95
        self.window_days = int(window_days)
        self.as_of = as_of
        self.detector = detector
        self.licenses_dissolve = bool(licenses_dissolve)
        self.note = note
        return self

    @property
    def p_act_given_fire(self):
        return self[0]

    @property
    def n_fires(self):
        return self[1]

    @property
    def status(self):
        return self[2]

    def _asdict(self):
        return {
            "p_act_given_fire": self[0],
            "n_fires": self[1],
            "status": self[2],
            "n_acts": self.n_acts,
            "n_fires_window_open": self.n_fires_window_open,
            "p_upper_bound_95": self.p_upper_bound_95,
            "window_days": self.window_days,
            "as_of": self.as_of,
            "detector": self.detector,
            "licenses_dissolve": self.licenses_dissolve,
            "note": self.note,
        }

    def __repr__(self):
        return "ViEstimate(p=%r, n=%r, status=%r, acts=%r, open=%r)" % (
            self[0], self[1], self[2], self.n_acts, self.n_fires_window_open)


def parse_ts(value: Any) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp into an aware UTC datetime, or None.

    Accepts a trailing 'Z'. A naive timestamp is interpreted as UTC rather
    than rejected, because the history is written by one machine; the
    assumption is declared here rather than hidden.
    """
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
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def zero_success_upper_bound(n: int, alpha: float = 0.05) -> Optional[float]:
    """Exact one-sided upper confidence bound on p given 0 successes in n trials.

    Clopper-Pearson with zero successes reduces to a closed form:

        p_upper = 1 - alpha ** (1 / n)

    This is what turns "we saw no remediations" into a quantified ceiling
    instead of a bare assertion. n=10 -> p <= 0.259; n=30 -> p <= 0.095;
    n=50 -> p <= 0.058. Reported alongside `measured-zero` so a reader can
    see how strong the zero actually is.
    """
    if n <= 0:
        return None
    if not 0.0 < alpha < 1.0:
        raise ValueError("alpha must be in (0, 1)")
    return 1.0 - math.exp(math.log(alpha) / n)


def _rows_for(history: Iterable[Dict[str, Any]], detector: str) -> List[Dict[str, Any]]:
    selected = []
    for row in history:
        if not isinstance(row, dict):
            continue
        if row.get("detector") != detector:
            continue
        stamp = parse_ts(row.get("ts"))
        if stamp is None:
            continue
        enriched = dict(row)
        enriched["_ts"] = stamp
        selected.append(enriched)
    # Deterministic ordering: timestamp, then kind, then a stable JSON-ish key.
    selected.sort(key=lambda r: (r["_ts"], str(r.get("kind", "")), str(r.get("run_id", ""))))
    return selected


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def estimate_v_i_detector(
    history: Sequence[Dict[str, Any]],
    window_days: int,
    detector: str,
    as_of: Any,
    min_fires: int = 10,
    held_by_policy: bool = False,
    require_remediation: bool = True,
    hold_reason: str = "",
) -> ViEstimate:
    """Estimate P(act|fire) for one detector over a closed observation window.

    Definitions, stated so the number is auditable:

      fire      a row with kind == "fire" and fired is True.
      act       within (t0, t0 + W] after a fire at t0 with metric m0:
                a later metric strictly below m0, AND -- when
                require_remediation is True -- a logged remediation row for
                the same detector in the same interval. The conjunction is
                the design's own falsifier guard: "the metric drops for an
                unrelated reason (guard: require the drop to coincide with a
                logged remediation run)".
      window
      closed    t0 + W <= as_of. Fires whose window has NOT closed are
                EXCLUDED from both numerator and denominator and reported as
                n_fires_window_open.

    That exclusion is the one non-obvious correctness point here. Counting a
    fire whose window is still open can only push P downward, and P downward
    is the direction that licenses DISSOLVE. Including them would let a
    detector be dissolved because its evidence had not finished arriving.
    Being wrong in the safe direction is not optional for this function.

    `held_by_policy` is a DECLARED-INPUT, not a measurement: the design's
    "a detector held by policy decision has P(act|fire)=0 by declaration".
    It short-circuits, because when acting is forbidden the fire history
    cannot speak to what would have happened.
    """
    if window_days <= 0:
        raise ValueError("window_days must be positive")
    if min_fires < 1:
        raise ValueError("min_fires must be at least 1")
    if not isinstance(detector, str) or not detector.strip():
        raise ValueError("detector must be a non-empty string")

    now = parse_ts(as_of)
    if now is None:
        raise ValueError("as_of must be an ISO-8601 timestamp or datetime")
    as_of_text = now.isoformat(timespec="seconds")
    window = timedelta(days=window_days)

    rows = _rows_for(history, detector)
    fires = [r for r in rows if r.get("kind", "fire") == "fire" and bool(r.get("fired"))]

    closed_fires = [r for r in fires if r["_ts"] + window <= now]
    open_fires = [r for r in fires if r["_ts"] + window > now]
    n_closed = len(closed_fires)
    n_open = len(open_fires)

    if held_by_policy:
        note = (
            "P(act|fire)=0 by declaration: the detector is held by policy, so no "
            "remediation is permitted and the fire history cannot speak to value. "
            "DECLARED-INPUT, not a measurement."
        )
        if hold_reason:
            note += " Declared reason: " + hold_reason
        return ViEstimate(
            p_act_given_fire=0.0,
            n_fires=n_closed,
            status=STATUS_HELD_BY_POLICY,
            n_acts=0,
            n_fires_window_open=n_open,
            p_upper_bound_95=None,
            window_days=window_days,
            as_of=as_of_text,
            detector=detector,
            licenses_dissolve=True,
            note=note,
        )

    n_acts = 0
    for fire in closed_fires:
        start = fire["_ts"]
        end = start + window
        baseline = fire.get("metric")
        if not _is_number(baseline):
            # A fire with no comparable magnitude cannot evidence a drop.
            # It stays in the denominator: the detector fired and nothing
            # measurable followed, which is exactly a non-act.
            continue
        dropped = False
        remediated = False
        for other in rows:
            stamp = other["_ts"]
            if not (start < stamp <= end):
                continue
            kind = other.get("kind", "fire")
            if kind == "remediation":
                remediated = True
            elif _is_number(other.get("metric")) and other["metric"] < baseline:
                dropped = True
        if dropped and (remediated or not require_remediation):
            n_acts += 1

    if n_closed == 0:
        return ViEstimate(
            p_act_given_fire=0.0,
            n_fires=0,
            status=STATUS_INSUFFICIENT_N,
            n_acts=0,
            n_fires_window_open=n_open,
            p_upper_bound_95=None,
            window_days=window_days,
            as_of=as_of_text,
            detector=detector,
            licenses_dissolve=False,
            note=(
                "No fire has a closed %d-day window yet (%d still open). 0.0 here is "
                "the absence of evidence, NOT a measured zero, and licenses nothing."
                % (window_days, n_open)
            ),
        )

    p = n_acts / float(n_closed)

    if n_acts > 0:
        return ViEstimate(
            p_act_given_fire=p,
            n_fires=n_closed,
            status=STATUS_POSITIVE_NEEDS_INCIDENT_COST,
            n_acts=n_acts,
            n_fires_window_open=n_open,
            p_upper_bound_95=None,
            window_days=window_days,
            as_of=as_of_text,
            detector=detector,
            licenses_dissolve=False,
            note=(
                "P(act|fire)=%.4f > 0 over %d closed-window fires. A dollar v_i would "
                "additionally need [cost(incident if unremediated) - cost(remediate now)], "
                "which has no ground truth on disk. No dollar figure is emitted."
                % (p, n_closed)
            ),
        )

    if n_closed < min_fires:
        return ViEstimate(
            p_act_given_fire=0.0,
            n_fires=n_closed,
            status=STATUS_INSUFFICIENT_N,
            n_acts=0,
            n_fires_window_open=n_open,
            p_upper_bound_95=zero_success_upper_bound(n_closed),
            window_days=window_days,
            as_of=as_of_text,
            detector=detector,
            licenses_dissolve=False,
            note=(
                "0 acts over only %d closed-window fires (min_fires=%d). Consistent with "
                "zero but too thin to call it one; 95%% upper bound on p is still %.3f."
                % (n_closed, min_fires, zero_success_upper_bound(n_closed) or 1.0)
            ),
        )

    bound = zero_success_upper_bound(n_closed)
    return ViEstimate(
        p_act_given_fire=0.0,
        n_fires=n_closed,
        status=STATUS_MEASURED_ZERO,
        n_acts=0,
        n_fires_window_open=n_open,
        p_upper_bound_95=bound,
        window_days=window_days,
        as_of=as_of_text,
        detector=detector,
        licenses_dissolve=True,
        note=(
            "0 acts over %d closed-window fires: a MEASURED ceiling, not an assumed one. "
            "95%% one-sided upper bound on P(act|fire) is %.3f. DISSOLVE (or demote to a "
            "weekly digest) is licensed without any incident-cost accounting."
            % (n_closed, bound or 1.0)
        ),
    )


def vi_row_fields(estimate: ViEstimate, prefix: str = "v_i") -> Dict[str, Any]:
    """Fields to merge into a blanket-calculus ledger row.

    Deliberately emits NO dollar v_i under any status. The script's existing
    invariant -- it never fabricates v_i -- is preserved by construction:
    there is no code path here that can produce one.
    """
    return {
        prefix + "_status": estimate.status,
        prefix + "_p_act_given_fire": round(estimate.p_act_given_fire, 6),
        prefix + "_n_fires": estimate.n_fires,
        prefix + "_n_acts": estimate.n_acts,
        prefix + "_n_fires_window_open": estimate.n_fires_window_open,
        prefix + "_p_upper_bound_95": (
            None if estimate.p_upper_bound_95 is None else round(estimate.p_upper_bound_95, 6)
        ),
        prefix + "_window_days": estimate.window_days,
        prefix + "_licenses_dissolve": estimate.licenses_dissolve,
        prefix + "_honesty": (
            "[DECLARED]" if estimate.status == STATUS_HELD_BY_POLICY else "[MEASURED-disk]"
        ),
        prefix + "_note": estimate.note,
        prefix + "_as_of": estimate.as_of,
    }
