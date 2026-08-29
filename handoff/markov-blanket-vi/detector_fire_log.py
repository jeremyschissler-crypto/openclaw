"""Append-only fire-history log for deterministic detectors.

Method 3 instrumentation from `markov-blanket-economy/SKILL.md` §"v_i estimation"
(2026-08-29), which specified but did not build:

    each detector's state-write also appends {"ts","detector","metric","fired"}
    to a new append-only ~/EdensGate/workspace/scripts/.detector-fire-history.jsonl

This module is that writer.

Detector-contract declarations (references/detector-contract.md):
  layer            : cross-cutting (instrumentation, not a detector itself)
  inputs           : none read; this module only writes
  signal           : n/a (records another detector's signal)
  error target     : serves P(act|fire) estimation for v_i, not an error target of its own
  zero-model-call  : yes -- stdlib only, no network imports. Verify with
                     zero_model_call_check.py, which is the runnable test the
                     contract requires.
  report-only      : n/a (write-only instrumentation, changes no behavior)
  log destination  : the `history_path` argument; one append-only JSONL

SCHEMA NOTE (an honest deviation, declared rather than silent):
The SKILL.md names the row schema as {"ts","detector","metric","fired"}. This
module writes exactly those four keys on every row and adds one more, "kind".
The named schema is therefore a strict subset of what is written. "kind" is
required because the design's own falsifier guard -- "require the drop to
coincide with a logged remediation run" -- cannot be evaluated unless
remediation runs are also in the history. A reader that ignores "kind" sees
precisely the schema the design named.

Zero third-party dependencies. Python 3.8+.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional

__all__ = [
    "KIND_FIRE",
    "KIND_REMEDIATION",
    "utc_now_iso",
    "record_fire",
    "record_remediation",
    "append_row",
    "read_history",
]

KIND_FIRE = "fire"
KIND_REMEDIATION = "remediation"

_VALID_KINDS = (KIND_FIRE, KIND_REMEDIATION)


def utc_now_iso() -> str:
    """Current UTC time as a sortable ISO-8601 string with explicit offset.

    Isolated in one function so callers that need determinism (tests, replays)
    can pass an explicit `ts` instead and never reach a clock.
    """
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validate(detector: str, ts: str, kind: str) -> None:
    if not isinstance(detector, str) or not detector.strip():
        raise ValueError("detector must be a non-empty string")
    if "\n" in detector or "\r" in detector:
        raise ValueError("detector must not contain newlines")
    if not isinstance(ts, str) or not ts.strip():
        raise ValueError("ts must be a non-empty ISO-8601 string")
    if kind not in _VALID_KINDS:
        raise ValueError("kind must be one of %r, got %r" % (_VALID_KINDS, kind))


def append_row(history_path: str, row: Mapping[str, Any]) -> None:
    """Append exactly one JSON object as one line, durably.

    Uses O_APPEND so concurrent writers from separate detector processes
    interleave whole lines rather than corrupting each other: a single write()
    of less than PIPE_BUF bytes to an O_APPEND fd is atomic on POSIX. Rows are
    kept small and are serialised with sort_keys for byte-stable output.
    """
    line = json.dumps(row, sort_keys=True, separators=(",", ":"), default=str) + "\n"
    payload = line.encode("utf-8")
    directory = os.path.dirname(os.path.abspath(history_path))
    if directory and not os.path.isdir(directory):
        os.makedirs(directory, exist_ok=True)
    fd = os.open(history_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, payload)
        os.fsync(fd)
    finally:
        os.close(fd)


def record_fire(
    history_path: str,
    detector: str,
    metric: Optional[float],
    fired: bool,
    ts: Optional[str] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Record one detector evaluation. Returns the row that was written.

    `fired` False rows are worth keeping: they are the denominator context for
    how often the detector looks without seeing anything, and they cost one
    line. `estimate_v_i_detector` counts only fired=True rows as fires.
    """
    stamp = ts if ts is not None else utc_now_iso()
    _validate(detector, stamp, KIND_FIRE)
    if metric is not None and not isinstance(metric, (int, float)):
        raise ValueError("metric must be a number or None")
    if isinstance(metric, bool):
        raise ValueError("metric must not be a bool")
    row: Dict[str, Any] = {
        "ts": stamp,
        "detector": detector,
        "metric": metric,
        "fired": bool(fired),
        "kind": KIND_FIRE,
    }
    if extra:
        for key, value in extra.items():
            if key not in row:
                row[key] = value
    append_row(history_path, row)
    return row


def record_remediation(
    history_path: str,
    detector: str,
    run_id: str,
    ts: Optional[str] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Record that a remediation actually ran for `detector`.

    This is the evidence half of the design's falsifier guard: a metric drop
    alone does not count as an act, because the metric can fall for unrelated
    reasons. Without a row here, a drop is never scored as a remediation.
    """
    stamp = ts if ts is not None else utc_now_iso()
    _validate(detector, stamp, KIND_REMEDIATION)
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id must be a non-empty string")
    row: Dict[str, Any] = {
        "ts": stamp,
        "detector": detector,
        "metric": None,
        "fired": False,
        "kind": KIND_REMEDIATION,
        "run_id": run_id,
    }
    if extra:
        for key, value in extra.items():
            if key not in row:
                row[key] = value
    append_row(history_path, row)
    return row


def read_history(history_path: str, skip_malformed: bool = True) -> list:
    """Read the history back. Missing file reads as empty, never as an error.

    A missing history is a real state -- instrumentation not yet deployed --
    and must be distinguishable downstream from "deployed and never fired".
    `estimate_v_i_detector` makes that distinction via n_fires plus status;
    this function deliberately does not fabricate rows to paper over it.
    """
    if not os.path.exists(history_path):
        return []
    rows = []
    with open(history_path, "r", encoding="utf-8") as handle:
        for raw in handle:
            raw = raw.strip()
            if not raw:
                continue
            try:
                parsed = json.loads(raw)
            except ValueError:
                if skip_malformed:
                    continue
                raise
            if isinstance(parsed, dict):
                rows.append(parsed)
            elif not skip_malformed:
                raise ValueError("history row is not a JSON object: %r" % (raw,))
    return rows
