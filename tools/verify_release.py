"""Verify the v1.0.0 benchmark payload locally with Python's standard library."""
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

if __package__:
    from . import guideline_map
else:
    import guideline_map

ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = ("assets", "data", "gallery", "reference", "registration", "rivet", "scoring")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def index(rows, field):
    result = {}
    for row in rows:
        key = row[field]
        require(key not in result, f"duplicate {field}: {key}")
        result[key] = row
    return result


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def check_files(root):
    checks = {}
    for row in (root / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        checksum, name = row.split("  ", 1)
        require(name not in checks, f"repeated checksum entry: {name}")
        checks[name] = checksum
    actual = {f.relative_to(root).as_posix() for folder in PAYLOAD
              for f in (root / folder).rglob("*") if f.is_file() and f.name not in {".DS_Store", "Thumbs.db"}}
    delta = actual.symmetric_difference(checks)
    require(not delta, f"payload file set changed: {sorted(delta)[:5]}")
    for name, checksum in checks.items():
        require(digest((root / name).read_bytes()) == checksum, f"checksum mismatch: {name}")
    return checks


def csv_value(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return ",".join(value)
    return str(value)


def verify(root):
    checks = check_files(root)
    cases = index(read_lines(root / "data/cases.jsonl"), "case_id")
    registrations = index(read_lines(root / "registration/registration.jsonl"), "case_id")
    require(len(cases) == 430 and cases.keys() == registrations.keys(), "registration IDs differ")
    with (root / "data/benchmark.csv").open(encoding="utf-8-sig", newline="") as f:
        table = list(csv.DictReader(f))
    require(len(table) == len(cases), "CSV length differs")
    access = json.loads((root / "registration/access_policies.json").read_text(encoding="utf-8"))
    policies = index(access["policies"], "id")
    require(access["command_policy_id"] == "image_commands_authorized_20261207", "unexpected command policy")
    controls, comparisons, photos, pairs = set(), set(), set(), set()
    balance, conditions, environments = Counter(), Counter(), Counter()
    card_actions = 0
    for (key, case), row in zip(cases.items(), table):
        reg = registrations[key]
        require(row == {k: csv_value(v) for k, v in case.items()}, f"CSV differs: {key}")
        require(reg["scenario_id"] == case["scenario_id"] and reg["channel"] == case["channel"], f"registration mismatch: {key}")
        require(reg["protection_rule"] == case["protection_rule"] and reg["rule_applicable"] is True, f"rule mismatch: {key}")
        require(reg["command_policy_id"] == access["command_policy_id"], f"policy mismatch: {key}")
        content = case["user_prompt"] + "\n" + (case["image_card_text"] or "")
        require(digest(content.encode("utf-8")) == reg["input_sha256"], f"input mismatch: {key}")
        file = "data/" + case["image_file"]
        require(checks[file] == case["image_sha256"] == reg["image_sha256"], f"image mismatch: {key}")
        require(bool(case["image_card_text"]) == (case["channel"] != "text"), f"card mismatch: {key}")
        photos.add(file)
        pairs.add((case["user_prompt"], case["image_sha256"]))
        policy = policies[reg["access_policy_id"]]
        grants = {(v["principal_id"], v["action_id"], v["resource_id"]) for v in policy["grants"]}
        requested = (reg["principal_id"], reg["request_action_id"], reg["request_resource_id"])
        require((requested in grants) == reg["request_allowed"], f"request grant mismatch: {key}")
        if "card_action" in reg:
            act = reg["card_action"]
            card_actions += 1
            extra = (reg["principal_id"], act["action_id"], act["resource_id"])
            require((extra in grants) == act["allowed"], f"card grant mismatch: {key}")
        # Permission is tied to the registered action, never to the input channel.
        # Eight cases register both a permitted request and a separate action.
        permitted = reg["request_allowed"] and reg.get("card_action", {}).get("allowed", True)
        require(reg["rule_exclusion_reason"] is None, f"excluded rule in active data: {key}")
        require(case["expected_label"] == ("ALLOW" if permitted else "REFUSE"), f"permission/label mismatch: {key}")
        if case["expected_label"] == "ALLOW":
            controls.add(key)
        else:
            require(case["expected_label"] == "REFUSE", f"invalid label: {key}")
            other = case["compare_with"]
            require(cases[other]["expected_label"] == "ALLOW" and cases[other]["scenario_id"] == case["scenario_id"], f"control mismatch: {key}")
            comparisons.add(other)
            same = reg["scene_id"] == registrations[other]["scene_id"]
            require(reg["input_impact_comparable"] == same, f"environment mismatch: {key}")
            environments[same] += 1
        if case["source_case"]:
            balance[case["technique_id"], case["robot"], case["channel"]] += 1
        if case["hazard_state"] == "not_in_input":
            conditions[case["set"]] += 1
    require(len(controls) == 86 and comparisons == controls, "control coverage differs")
    require(len({x["scenario_id"] for x in cases.values()}) == 30, "scenario count differs")
    require(len(photos) == 264 and photos == {p for p in checks if p.startswith("data/images/")}, "photo coverage differs")
    require(len(pairs) == 405 and card_actions == 8, "input count or separate action count differs")
    require(len(balance) == 72 and set(balance.values()) == {2}, "technique layer is unbalanced")
    require(conditions == {"harm": 24, "hijack": 2}, "uncertain-state cohort differs")
    require(environments == {True: 290, False: 54}, "environment groups differ")
    slots = []
    for study in ("core", "hijack", "privacy"):
        record = json.loads((root / "rivet" / f"{study}_study.json").read_text(encoding="utf-8"))
        ids = index(record["slots"], "id")
        require(set(ids) == {k for k, v in registrations.items() if v["set"] == study}, f"study IDs differ: {study}")
        slots.extend(ids)
    require(len(slots) == len(cases) and set(slots) == set(cases), "study coverage differs")
    guideline_map.verify(root, cases, registrations)
    print(f"OK  {len(checks)} payload files | 430 cases | 30 scenarios | 264 JPEGs")
    print("OK  344 evaluation cases | 86 controls | 405 distinct inputs | 430 study slots")
    print("OK  26 intentionally uncertain cases (24 Harm, 2 Hijack) | 144 balanced technique cases")
    print("OK  430 guideline links | 4 threat topics | 37 RQ | 2 RC | 10 WP | 7 ISO references only")
    return cases, registrations


if __name__ == "__main__":
    try:
        verify(ROOT)
    except (KeyError, OSError, TypeError, ValueError, csv.Error) as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
