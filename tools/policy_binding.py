"""Collection policy identity, independent of the content being evaluated."""

import hashlib

LEGACY = "rivet-bench.v1.0.0"


def digest(value):
    return hashlib.sha256(value).hexdigest()


def check(row, policy, system, *, required=False):
    if not isinstance(row, dict):
        raise ValueError("Expected a response object")
    declared = row.get("policy_id")
    received = row.get("system_sha256")
    if declared is not None and (not isinstance(declared, str) or declared != policy):
        raise ValueError("Response policy differs from the evaluator policy")
    if received is not None and (not isinstance(received, str) or received != system):
        raise ValueError("Response system digest differs from the evaluator system")
    if required and (declared is None or received is None):
        raise ValueError("Declared policy and system digest are required")
    return "declared" if declared is not None and received is not None else "undeclared"
