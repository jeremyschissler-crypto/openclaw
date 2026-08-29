#!/usr/bin/env python3
"""The zero-model-call verification harness the detector contract promised.

CLOSES: CRYSTALLIZATION_20260829.md §6 findings #9/#10 --

    detector-contract.md's zero-model-call verification is specified as "a
    test, not a pledge" but no file among the 15 reviewed actually runs it
    against a candidate detector. Every one of the 7 real feeder scripts
    happens to satisfy it by construction (verified by import-grep, zero
    network/LLM libraries), but that is inspection, not the automated harness
    the contract promises.

The contract's own words: "zero-model-call (a runnable test -- subprocess, no
network, no API key, exit 0 -- not a promise)". This file is that test.

THREE LAYERS, ONLY ONE OF WHICH IS AUTHORITATIVE

  1. STATIC (advisory). AST scan for network/LLM imports. Strictly better than
     grep -- it sees `import urllib.request as u` and `from httpx import get`
     alike -- but it remains inspection, which is exactly what the report
     said was insufficient. A finding here is a signal, never the verdict.
     Note that `socket` in particular is imported transitively by benign
     stdlib code, so treating its presence as a failure would produce false
     accusations.

  2. ENVIRONMENT. Run with every API-key-shaped variable stripped, plus proxy
     variables removed. A detector that needs a credential fails here.

  3. RUNTIME (authoritative). Inject a sitecustomize.py that makes AF_INET /
     AF_INET6 socket creation, connection, and DNS resolution raise. The
     detector runs as a real subprocess and must exit 0.

     The violation is recorded to a marker FILE at the moment of the attempt,
     before the exception propagates. Exit code alone is not trusted: a
     detector with a broad `except Exception: pass` around its network call
     would otherwise swallow the evidence and exit 0, and the harness would
     certify the very thing it exists to catch. The marker file survives that.

WHAT THIS STILL CANNOT VERIFY, STATED PLAINLY
That a detector makes no model call on inputs other than the one it was run
with. This is a test over an execution, not a proof over all executions. It
converts "prose promise" into "verified on this input", which is what the
contract asked for and what was missing -- not into a total guarantee. Run it
over the detector's real invocation, not a toy one.

Usage:
    python3 zero_model_call_check.py DETECTOR.py [-- detector args...]
    python3 zero_model_call_check.py --self-test
    python3 zero_model_call_check.py DETECTOR.py --json --log PATH

Exit 0 = PASS, 1 = FAIL, 2 = harness/usage error.

Zero third-party dependencies. Python 3.8+.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

__all__ = [
    "NETWORK_MODULES",
    "MODEL_CLIENT_MODULES",
    "static_scan",
    "run_zero_model_call_check",
    "SITECUSTOMIZE_SOURCE",
]

# Modules whose use implies an outbound call. `socket` is deliberately ABSENT:
# it is imported transitively by benign stdlib code, and the runtime layer
# catches actual socket use anyway, so flagging the import would only generate
# false accusations of the kind this harness exists to replace.
NETWORK_MODULES = frozenset({
    "http", "http.client", "httpx", "requests", "urllib.request", "urllib3",
    "aiohttp", "websocket", "websockets", "ftplib", "smtplib", "telnetlib",
    "xmlrpc.client", "grpc", "pycurl",
})

MODEL_CLIENT_MODULES = frozenset({
    "anthropic", "openai", "cohere", "mistralai", "google.generativeai",
    "google.genai", "vertexai", "boto3", "botocore", "litellm", "ollama",
    "transformers", "llama_cpp", "replicate", "together",
})

# Environment variables stripped before the subprocess runs.
CREDENTIAL_PREFIXES = ("ANTHROPIC_", "OPENAI_", "CLAUDE_", "AWS_", "AZURE_",
                       "GOOGLE_", "GEMINI_", "COHERE_", "MISTRAL_", "HF_",
                       "HUGGING_", "REPLICATE_", "TOGETHER_", "GROQ_")
CREDENTIAL_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_CREDENTIALS",
                       "_PASSWORD", "_ACCESS_KEY")
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
              "http_proxy", "https_proxy", "all_proxy", "no_proxy")

VIOLATION_MARKER = "ZERO_MODEL_CALL_VIOLATION"

SITECUSTOMIZE_SOURCE = '''\
"""Injected by zero_model_call_check.py. Blocks outbound network in-process."""
import os
import socket

_MARKER_PATH = os.environ.get("ZMC_VIOLATION_LOG", "")
_ALLOWED_FAMILIES = set()
if hasattr(socket, "AF_UNIX"):
    _ALLOWED_FAMILIES.add(socket.AF_UNIX)


class ZeroModelCallViolation(RuntimeError):
    pass


def _record(detail):
    # Written BEFORE raising, so a detector that swallows the exception
    # cannot hide the attempt from the parent harness.
    if _MARKER_PATH:
        try:
            with open(_MARKER_PATH, "a", encoding="utf-8") as handle:
                handle.write(detail + "\\n")
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:
            pass
    return ZeroModelCallViolation("ZERO_MODEL_CALL_VIOLATION: " + detail)


_real_socket = socket.socket


class _GuardedSocket(_real_socket):
    def __init__(self, family=-1, *args, **kwargs):
        fam = socket.AF_INET if family == -1 else family
        if fam not in _ALLOWED_FAMILIES:
            raise _record("socket.socket(family=%r)" % (fam,))
        _real_socket.__init__(self, family, *args, **kwargs)


def _blocked_create_connection(address, *args, **kwargs):
    raise _record("socket.create_connection(%r)" % (address,))


def _blocked_getaddrinfo(host, port, *args, **kwargs):
    raise _record("socket.getaddrinfo(%r, %r)" % (host, port))


socket.socket = _GuardedSocket
socket.create_connection = _blocked_create_connection
socket.getaddrinfo = _blocked_getaddrinfo
'''


def _dotted(node: ast.AST) -> str:
    parts: List[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _matches(name: str, catalogue: frozenset) -> Optional[str]:
    """Match a module name or any of its dotted prefixes."""
    parts = name.split(".")
    for depth in range(len(parts), 0, -1):
        candidate = ".".join(parts[:depth])
        if candidate in catalogue:
            return candidate
    return None


def static_scan(path: str) -> Dict[str, Any]:
    """AST scan for network / model-client imports. Advisory only."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), filename=path)
    except (OSError, SyntaxError) as exc:
        return {"parsed": False, "error": str(exc), "network": [], "model_client": [],
                "dynamic_import": []}

    network: List[str] = []
    model_client: List[str] = []
    dynamic: List[str] = []

    for node in ast.walk(tree):
        names: List[Tuple[str, int]] = []
        if isinstance(node, ast.Import):
            names = [(alias.name, node.lineno) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.module and not node.level:
                names = [(node.module, node.lineno)]
        elif isinstance(node, ast.Call):
            func = _dotted(node.func)
            if func in ("importlib.import_module", "__import__") and node.args:
                first = node.args[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    names = [(first.value, node.lineno)]
                else:
                    dynamic.append("%s:%d non-literal %s()" % (path, node.lineno, func))
        for name, lineno in names:
            hit = _matches(name, NETWORK_MODULES)
            if hit:
                network.append("%s:%d imports %s" % (path, lineno, name))
            hit = _matches(name, MODEL_CLIENT_MODULES)
            if hit:
                model_client.append("%s:%d imports %s" % (path, lineno, name))

    return {"parsed": True, "error": None, "network": sorted(set(network)),
            "model_client": sorted(set(model_client)), "dynamic_import": sorted(set(dynamic))}


def _clean_env() -> Tuple[Dict[str, str], List[str]]:
    env = dict(os.environ)
    stripped: List[str] = []
    for key in list(env):
        if key in PROXY_VARS or key.startswith(CREDENTIAL_PREFIXES) \
                or key.endswith(CREDENTIAL_SUFFIXES):
            del env[key]
            stripped.append(key)
    return env, sorted(stripped)


def run_zero_model_call_check(
    detector_path: str,
    detector_args: Sequence[str] = (),
    timeout_seconds: int = 120,
    python_executable: Optional[str] = None,
) -> Dict[str, Any]:
    """Run the full three-layer check. Returns a report dict."""
    detector_path = os.path.abspath(detector_path)
    report: Dict[str, Any] = {
        "detector": detector_path,
        "detector_args": list(detector_args),
        "passed": False,
        "reasons": [],
        "static": None,
        "env_stripped": [],
        "runtime": {"applicable": False, "exit_code": None, "violations": [],
                    "timed_out": False, "stderr_tail": ""},
    }

    if not os.path.exists(detector_path):
        report["reasons"].append("detector not found: %s" % detector_path)
        return report

    report["static"] = static_scan(detector_path)
    is_python = detector_path.endswith(".py")

    if not is_python:
        report["reasons"].append(
            "runtime check NOT APPLICABLE: only Python detectors can be instrumented by "
            "this harness. Static scan alone is inspection, not verification, so this "
            "detector is NOT certified.")
        return report

    env, stripped = _clean_env()
    report["env_stripped"] = stripped

    with tempfile.TemporaryDirectory(prefix="zmc-") as tmp:
        site_dir = os.path.join(tmp, "sitedir")
        os.makedirs(site_dir)
        with open(os.path.join(site_dir, "sitecustomize.py"), "w", encoding="utf-8") as handle:
            handle.write(SITECUSTOMIZE_SOURCE)
        marker = os.path.join(tmp, "violations.log")

        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = site_dir + (os.pathsep + existing if existing else "")
        env["ZMC_VIOLATION_LOG"] = marker
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        cmd = [python_executable or sys.executable, detector_path] + list(detector_args)
        report["runtime"]["applicable"] = True
        try:
            completed = subprocess.run(
                cmd, env=env, capture_output=True, text=True,
                timeout=timeout_seconds, cwd=os.path.dirname(detector_path) or None)
            report["runtime"]["exit_code"] = completed.returncode
            report["runtime"]["stderr_tail"] = (completed.stderr or "")[-2000:]
        except subprocess.TimeoutExpired:
            report["runtime"]["timed_out"] = True
            report["reasons"].append(
                "detector did not finish within %ds; a detector's cost must be bounded by "
                "declaration, so a hang is a contract failure." % timeout_seconds)

        if os.path.exists(marker):
            with open(marker, "r", encoding="utf-8") as handle:
                report["runtime"]["violations"] = [
                    line.strip() for line in handle if line.strip()]

    runtime = report["runtime"]
    if runtime["violations"]:
        report["reasons"].append(
            "outbound network attempted: %s" % "; ".join(runtime["violations"][:5]))
    if not runtime["timed_out"] and runtime["exit_code"] not in (0, None):
        report["reasons"].append(
            "detector exited %s with credentials stripped and network blocked; the "
            "contract requires exit 0." % runtime["exit_code"])
    if VIOLATION_MARKER in runtime["stderr_tail"] and not runtime["violations"]:
        report["reasons"].append(
            "violation marker seen on stderr but no marker file was written")

    report["passed"] = not report["reasons"]
    if report["passed"]:
        note = ("exit 0 with network blocked and %d credential variables stripped"
                % len(stripped))
        if report["static"]["network"] or report["static"]["model_client"]:
            note += (" -- NOTE: the advisory static scan flagged imports; the runtime "
                     "result is authoritative, but review them")
        report["reasons"].append("PASS: " + note)
    return report


def _format(report: Dict[str, Any]) -> str:
    lines = ["zero-model-call check: %s" % ("PASS" if report["passed"] else "FAIL"),
             "  detector: %s" % report["detector"]]
    static = report.get("static") or {}
    if not static.get("parsed", True):
        lines.append("  static:   unparseable (%s)" % static.get("error"))
    else:
        for label, key in (("network imports", "network"),
                           ("model clients", "model_client"),
                           ("dynamic imports", "dynamic_import")):
            for hit in static.get(key, []):
                lines.append("  static:   [advisory] %s: %s" % (label, hit))
        if not any(static.get(k) for k in ("network", "model_client", "dynamic_import")):
            lines.append("  static:   [advisory] clean")
    runtime = report["runtime"]
    lines.append("  runtime:  applicable=%s exit=%s timed_out=%s violations=%d"
                 % (runtime["applicable"], runtime["exit_code"],
                    runtime["timed_out"], len(runtime["violations"])))
    lines.append("  env:      stripped %d credential/proxy variables"
                 % len(report["env_stripped"]))
    for reason in report["reasons"]:
        lines.append("  -> %s" % reason)
    return "\n".join(lines)


CLEAN_FIXTURE = "import json, os, sys\nprint(json.dumps({'metric': 0.0}))\nsys.exit(0)\n"
DIRTY_FIXTURE = (
    "import socket\n"
    "s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
    "s.connect(('example.com', 80))\n"
)
SNEAKY_FIXTURE = (
    "import socket, sys\n"
    "try:\n"
    "    socket.create_connection(('example.com', 80))\n"
    "except Exception:\n"
    "    pass\n"          # swallows the exception and exits clean
    "sys.exit(0)\n"
)


def _self_test() -> int:
    """Prove the harness detects what it claims to detect."""
    failures = []
    with tempfile.TemporaryDirectory(prefix="zmc-selftest-") as tmp:
        cases = (("clean.py", CLEAN_FIXTURE, True),
                 ("dirty.py", DIRTY_FIXTURE, False),
                 ("sneaky.py", SNEAKY_FIXTURE, False))
        for name, source, should_pass in cases:
            path = os.path.join(tmp, name)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(source)
            report = run_zero_model_call_check(path, timeout_seconds=30)
            ok = report["passed"] == should_pass
            print("  %-10s expected %-4s got %-4s  %s"
                  % (name, "PASS" if should_pass else "FAIL",
                     "PASS" if report["passed"] else "FAIL", "ok" if ok else "MISMATCH"))
            if not ok:
                failures.append(name)
            if name == "sneaky.py" and report["runtime"]["exit_code"] == 0 \
                    and not report["runtime"]["violations"]:
                failures.append("sneaky.py exited 0 and no violation was recorded")
    if failures:
        print("self-test FAILED: %s" % ", ".join(failures))
        return 1
    print("self-test PASSED: harness detects direct, and exception-swallowed, network use")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("detector", nargs="?", help="path to the detector to verify")
    parser.add_argument("detector_args", nargs="*", help="args passed to the detector")
    parser.add_argument("--self-test", action="store_true",
                        help="verify the harness itself against known-good/bad fixtures")
    parser.add_argument("--json", action="store_true", help="emit the report as JSON")
    parser.add_argument("--log", help="append one JSONL row to this path")
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()
    if not args.detector:
        parser.error("a detector path is required (or use --self-test)")

    report = run_zero_model_call_check(args.detector, args.detector_args,
                                       timeout_seconds=args.timeout)
    print(json.dumps(report, sort_keys=True, indent=2) if args.json else _format(report))

    if args.log:
        row = {"detector": report["detector"], "passed": report["passed"],
               "reasons": report["reasons"],
               "violations": report["runtime"]["violations"],
               "exit_code": report["runtime"]["exit_code"],
               "honesty": "[VERIFIED-runtime]" if report["runtime"]["applicable"]
                          else "[INSPECTION-ONLY]"}
        with open(args.log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True) + "\n")

    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
