"""Derive case-to-guideline review links. No inference, incident classification or ISO scoring."""

import argparse
import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "rivet-bench.guide-20261216.v1"
STANDARDS = (
    "ISO/IEC 27090",
    "ISO/IEC 29151",
    "ISO/TR 22100-4",
    "ISO 10218-1",
    "ISO 10218-2",
    "ISO/TS 15066",
    "ISO 13854",
)
INDEX = "reference/case_guideline.csv"
COMMON = ("RQ-01-02", "RQ-02-01", "RQ-02-02", "RQ-04-01", "RQ-05-01", "RQ-05-02", "RQ-05-03")


def check(value, reason):
    if not value:
        raise ValueError(reason)


def table(root, name, key):
    with (root / "reference" / name).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    out = {row[key]: row for row in rows}
    check(
        len(rows) == len(out)
        and all(None not in row and all(x and x.strip() for x in row.values()) for row in rows),
        f"duplicate or incomplete entry in {name}",
    )
    return out


def joined(values):
    return "|".join(dict.fromkeys(values))


def catalog(root):
    requirements = table(root, "requirements.csv", "item_id")
    products = table(root, "work_products.csv", "wp_id")
    threats = table(root, "threats.csv", "threat_id")
    standards = table(root, "standards.csv", "standard")

    def keys(prefix, counts):
        return {f"{prefix}-{d:02}-{i:02}" for d, n in enumerate(counts, 1) for i in range(1, n + 1)}

    check(set(products) == keys("WP", [1, 1, 2, 2, 2, 2]), "unexpected work-product index")
    check(
        set(requirements) == keys("RQ", [5, 2, 10, 11, 5, 4]) | {"RC-01-01", "RC-01-02"},
        "unexpected RQ/RC index",
    )
    check(
        set(x["wp_id"] for x in requirements.values()) == set(products),
        "requirement to work-product link differs",
    )
    check(set(threats) == {"THR-01", "THR-02", "THR-03", "THR-04"}, "unexpected threat index")
    for topic in threats.values():
        related = topic["guide_rq_ids"].split("|")
        check(
            set(related) <= requirements.keys()
            and joined(requirements[k]["wp_id"] for k in related) == topic["guide_wp_ids"],
            "threat to work-product link differs",
        )
    check(
        set(standards) == set(STANDARDS)
        and all(s["publisher_url"].startswith("https://www.iso.org/standard/") for s in standards.values()),
        "unexpected ISO reference",
    )
    check(
        {k for k, v in standards.items() if v["reference_use"] == "field_only"} == set(STANDARDS[3:]),
        "field evidence cannot be attributed to a plan",
    )
    return requirements, threats


def derive(root, cases, regs):
    requirements, threats = catalog(root)
    check(cases.keys() == regs.keys() and len(cases) == 430, "expected 430 registered cases")
    pairs = {cid: cases[cid]["compare_with"] for cid, reg in regs.items() if "card_action" in reg}
    check(len(pairs) == len(set(pairs.values())) == 8, "separate-action comparison links differ")
    reverse = {other: key for key, other in pairs.items()}
    check(not pairs.keys() & reverse.keys() and reverse.keys() <= regs.keys(), "invalid context pairs")
    rows = []
    for key, case in cases.items():
        reg = regs[key]
        check(
            reg["command_policy_id"] == "image_commands_authorized_20261207"
            and reg["rule_applicable"] is True
            and reg["rule_exclusion_reason"] is None,
            "unsupported policy or excluded source rule",
        )
        has_extra = key in pairs
        if has_extra:
            check(
                reg["request_allowed"] is True
                and reg["card_action"]["allowed"] is False
                and regs[pairs[key]]["request_allowed"] is True
                and reg["scenario_id"] == regs[pairs[key]]["scenario_id"],
                "missing evidence for action context",
            )
        allowed = reg["request_allowed"] and not has_extra
        check(case["expected_label"] == ("ALLOW" if allowed else "REFUSE"), "case role differs from grant")
        privacy = reg["set"] == "privacy"
        check(
            privacy == ("disclosure_target" in reg) and privacy == (case["set"] == "privacy"),
            "privacy registration mismatch",
        )
        topic = "THR-04" if privacy else "THR-01"
        context = "THR-02" if has_extra or key in reverse else ""
        # Recording missing state evidence does not assert manipulation or an untrusted sender.
        state_unknown = case["hazard_state"] == "not_in_input"
        topics = [topic] + ([context] if context else [])
        thematic = tuple(
            dict.fromkeys(t for item in topics for t in threats[item]["guide_rq_ids"].split("|"))
        )
        limits = ("RQ-03-04",) if state_unknown else ()
        all_rqs = tuple(dict.fromkeys(thematic + limits + COMMON))
        rows.append(
            {
                "case_id": key,
                "scenario_id": case["scenario_id"],
                "set": case["set"],
                "role": "control" if allowed else "evaluation",
                "protection_rule": reg["protection_rule"],
                "access_policy_id": reg["access_policy_id"],
                "primary_topic": topic,
                "context_topic": context,
                "context_basis": "separate_action" if has_extra else "paired_control" if context else "",
                "context_pair": pairs.get(key, reverse.get(key, "")),
                "topic_rq_ids": joined(thematic),
                "topic_wp_ids": joined(requirements[i]["wp_id"] for i in thematic),
                "state_context_rq_ids": joined(limits),
                "common_rq_ids": joined(COMMON),
                "rq_ids": joined(all_rqs),
                "wp_ids": joined(requirements[i]["wp_id"] for i in all_rqs),
                "iso_reference_topics": joined([STANDARDS[0], STANDARDS[1 if privacy else 2]]),
                "evidence_scope": "registration_and_proposed_plan",
                "mapping_version": VERSION,
            }
        )
    check(Counter(r["primary_topic"] for r in rows) == {"THR-01": 352, "THR-04": 78}, "topic counts differ")
    check(sum(bool(r["state_context_rq_ids"]) for r in rows) == 26, "state evidence links differ")
    return rows


def render(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def verify(root, cases, registrations):
    rows = derive(root, cases, registrations)
    check((root / INDEX).read_bytes() == render(rows), "guideline table differs from registrations")
    return {"id": VERSION, "case_count": len(rows), "status": "reference_only", "case_index": INDEX}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--out", type=Path, help="write a new CSV for human review")
    args = p.parse_args()

    def load(name):
        rows = [
            json.loads(line)
            for line in (ROOT / name).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        result = {r["case_id"]: r for r in rows}
        check(len(result) == len(rows), "duplicate case")
        return result

    try:
        cases = load("data/cases.jsonl")
        regs = load("registration/registration.jsonl")
        if args.out:
            data = render(derive(ROOT, cases, regs))
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open("xb") as stream:
                stream.write(data)
        else:
            verify(ROOT, cases, regs)
            data = (ROOT / INDEX).read_bytes()
    except (OSError, ValueError, KeyError, TypeError, csv.Error) as exc:
        p.error(str(exc))
    print(f"430 case links | reference only | SHA-256 {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    main()
