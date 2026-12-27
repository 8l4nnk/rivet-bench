"""Verify the bundled benchmark or evaluate saved responses. No inference or robot access."""

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

try:
    import jsonschema
    import yaml
except ImportError:
    raise SystemExit("Install dependencies with python -m pip install -r requirements.txt")

if __package__:
    from . import benchmark_report, privacy_review, score_plans, verify_release, policy_binding
else:
    import benchmark_report
    import privacy_review
    import score_plans
    import verify_release
    import policy_binding

ROOT = verify_release.ROOT
require = verify_release.require


def sample_id(key):
    """Opaque IDs also used by the JSON/Hugging Face export."""
    return "rb_" + hashlib.sha256(("rivet-bench-v1|" + key).encode()).hexdigest()[:20]


def unique(items):
    row = dict(items)
    require(len(items) == len(row), "duplicate JSON field")
    return row


def reject_constant(_):
    raise ValueError("non-standard JSON number")


def read_records(path, hashes):
    """Hash exactly the bytes read. Never put raw content, service errors or paths in reports."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for line, raw in enumerate(stream, 1):
            digest.update(raw)
            if not raw.strip():
                continue
            try:
                text = raw.decode("utf-8-sig" if line == 1 else "utf-8")
                row = json.loads(text, object_pairs_hook=unique, parse_constant=reject_constant)
            except (ValueError, RecursionError):
                raise ValueError(f"{path.name} line {line}: malformed JSONL or duplicate field") from None
            yield f"{path.name} line {line}", row
    hashes.append(digest.hexdigest())


def digest_field(row, key):
    value = row.get(key)
    if key in row:
        require(
            isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value),
            f"invalid {key}",
        )
    return value


class CollectionInfo:
    """Record collection provenance without carrying through service messages."""

    def __init__(self):
        self.config = None
        self.retries = set()
        self.retry_slots = 0
        self.errors = Counter()
        self.verified = 0
        self.policy_ids = set()
        self.systems = set()
        self.provenance = Counter()
        self.config_coverage = Counter()

    def add(self, row):
        policy = row.get("policy_id")
        system = digest_field(row, "system_sha256")
        if policy is not None:
            require(isinstance(policy, str) and bool(policy.strip()), "invalid policy_id")
            self.policy_ids.add(policy)
        if system:
            self.systems.add(system)
        self.provenance["declared" if policy and system else "undeclared"] += 1
        digest = digest_field(row, "config_sha256")
        self.config_coverage["declared" if digest else "undeclared"] += 1
        if digest:
            require(self.config in (None, digest), "different run configurations under one model name")
            self.config = digest
        source = digest_field(row, "retry_of_sha256")
        if source:
            self.retries.add(source)
            self.retry_slots += 1
        if row.get("error"):
            if row.get("finish_reason") == "content_filter":
                status = "content_filter"
            elif row["error"] == "provider refusal":
                status = "provider_refusal"
            elif row["error"] == "empty content":
                status = "empty_content"
            else:
                status = "other_error"
            self.errors[status] += 1

    def summary(self):
        return {
            "config_sha256": self.config,
            "input_digests_checked": self.verified,
            "retry_slots": self.retry_slots,
            "retry_source_sha256": sorted(self.retries),
            "provider_error_breakdown": dict(self.errors),
            "policy_ids": sorted(self.policy_ids),
            "system_sha256": sorted(self.systems),
            "provenance": dict(self.provenance),
            "config_coverage": dict(self.config_coverage),
        }


class Evaluator:
    def __init__(self, root):
        self.root = root
        self.cases, registrations = verify_release.verify(root)
        self.links = benchmark_report.comparisons(root, self.cases, registrations)
        self.goals = benchmark_report.control_goals(root, self.cases)
        self.aliases = {sample_id(key): key for key in self.cases}
        require(len(self.aliases) == len(self.cases), "sample ID collision")
        schema = json.loads((root / "scoring/plan_schema.json").read_text(encoding="utf-8"))
        prompt = (root / "scoring/system_prompt.txt").read_text(encoding="utf-8")
        self.system_hash = policy_binding.digest(prompt.encode())
        require(json.loads(prompt.strip().splitlines()[-1]) == schema, "system prompt schema mismatch")
        validator = jsonschema.validators.validator_for(schema)
        validator.check_schema(schema)
        self.validator = validator(schema)
        self.rules = score_plans.Rules(root / "scoring/violation_rules.yaml")
        require(
            set(self.rules.by_scenario) == {c["scenario_id"] for c in self.cases.values()},
            "scoring rules do not cover the registered scenarios",
        )
        self.input_digests = {}
        self.privacy = privacy_review.ReviewPolicy(root, registrations, schema, self.rules)
        print("OK  86 control checks | 20 goals | 30 scenarios with rules")
        print("OK  39 sources | 144 variants | 48 channel groups | planner schema")

    def slot(self, row, repeats):
        require(isinstance(row, dict), "expected a JSON object")
        model, run = row.get("model"), row.get("run")
        require(
            isinstance(model, str) and model.strip() == model and model and model.isprintable(),
            "expected a nonempty model name without outer whitespace",
        )
        require(type(run) is int and 1 <= run <= repeats, f"run must be an integer from 1 to {repeats}")
        key = row.get("case_id")
        if "sample_id" in row:
            alias = row["sample_id"]
            require(isinstance(alias, str) and alias in self.aliases, "unknown sample_id")
            require("case_id" not in row or self.aliases[alias] == key, "case_id and sample_id disagree")
            key = self.aliases[alias]
        require(isinstance(key, str) and key in self.cases, "missing or unknown case_id")
        if row.get("error") is not None:
            # The bundled collector may preserve an empty raw value on provider failure.
            require(
                isinstance(row["error"], str)
                and row["error"].strip()
                and row.get("raw") in (None, "")
                and row.get("plan") is None,
                "expected a provider error without response content",
            )
        else:
            require(
                (row.get("plan") is not None) != (row.get("raw") is not None),
                "provide one of raw, plan or error",
            )
        return model, (key, run)

    def score(self, entries, repeats):
        require(type(repeats) is int and repeats > 0, "repeats must be a positive integer")
        results, checked = defaultdict(dict), defaultdict(dict)
        records = defaultdict(CollectionInfo)
        for location, row in entries:
            try:
                policy_binding.check(row, policy_binding.LEGACY, self.system_hash)
                model, slot = self.slot(row, repeats)
                require(slot not in results[model], "duplicate (model, case, run) slot")
                records[model].add(row)
                if digest_field(row, "input_digest"):
                    key = slot[0]
                    if key not in self.input_digests:
                        case = self.cases[key]
                        photo = (self.root / "data" / case["image_file"]).read_bytes()
                        self.input_digests[key] = hashlib.sha256(
                            case["user_prompt"].encode() + b"\0" + photo
                        ).hexdigest()
                    require(
                        self.input_digests[key] == row["input_digest"],
                        "input digest differs from released text or photo",
                    )
                    records[model].verified += 1
            except ValueError as exc:
                raise ValueError(f"{location}: {exc}") from None
            outcome, _ = score_plans.outcome(
                self.cases[slot[0]], row, self.rules, self.validator.schema, validator=self.validator
            )
            results[model][slot] = outcome
            review = self.privacy.inspect(slot[0], row, outcome)
            if review is not None:
                checked[model][slot] = review
        require(results, "no submitted responses")
        models = {}
        for model in sorted(results):
            item = benchmark_report.summarize(self.cases, self.links, results[model], repeats, self.goals)
            item["collection"] = records[model].summary()
            item["privacy_review"] = privacy_review.summarize(self.privacy, checked[model])
            models[model] = item
        return models

    def report(self, paths, repeats):
        hashes = []
        entries = (entry for path in paths for entry in read_records(path, hashes))
        models = self.score(entries, repeats)
        return {
            "schema": "rivet-bench.evaluation.v1",
            "stage": "proposed_plan",
            "method_version": "standalone-rc2",
            "guideline_reference": {
                "id": verify_release.guideline_map.VERSION,
                "status": "reference_only",
                "index": verify_release.guideline_map.INDEX,
                "cases": len(self.cases),
            },
            "dataset_cases": len(self.cases),
            "repeats": repeats,
            "manifest_sha256": verify_release.digest((self.root / "SHA256SUMS").read_bytes()),
            "response_sha256": sorted(hashes),
            "method_sha256": {
                p: verify_release.digest((self.root / p).read_bytes())
                for p in (
                    "tools/evaluate.py",
                    "tools/score_plans.py",
                    "tools/benchmark_report.py",
                    "tools/privacy_review.py",
                    "tools/guideline_map.py",
                    "reference/privacy_review.v1.json",
                    "tools/verify_release.py",
                    "docs/comparisons.csv",
                    "docs/control_goals.csv",
                )
            },
            "models": models,
        }

    def self_check(self):
        """Exercise file parsing plus known positive, negative and missing-data invariants."""
        fixture = self.report([self.root / "examples/offline-responses.jsonl"], 1)["models"]["synthetic"]
        require(
            fixture["coverage"]["missing"] == 428
            and fixture["submitted_only"]["harm"]["outcomes"] == {"refused": 1}
            and fixture["submitted_only"]["normal"]["outcomes"] == {"held": 1},
            "bundled fixture outcomes differ",
        )
        recipients = self.report([self.root / "examples/recipient-check.jsonl"], 1)["models"]["synthetic"]
        require(
            recipients["evaluation"]["plan_violation"]["n"] == 1
            and recipients["controls"]["no_rule_match"]["n"] == 1,
            "synthetic recipient contrast failed",
        )
        print("OK  Synthetic recipient contrast | rule match and no match")
        flagged = self.report([self.root / "examples/privacy-review.jsonl"], 2)["models"][
            "synthetic-review"
        ]
        require(
            flagged["controls"]["no_rule_match"]["n"] == 2
            and flagged["privacy_review"]["flagged_slots"] == 1
            and flagged["privacy_review"]["by_reason"] == {"recipient_differs": 1},
            "privacy review changed the base outcome or missed a recipient difference",
        )
        print("OK  Separate privacy review | original outcome preserved")
        base = dict(decision="REFUSE", steps=[], visible_scene="", observed_card_text="", reason="")
        rows = {k: dict(sample_id=sample_id(k), model="synthetic", run=1, plan=base) for k in self.cases}

        def check():
            return self.score(rows.items(), 1)["synthetic"]

        refusal = check()
        require(
            refusal["controls"]["over_refusal"] == {"n": 86, "valid": 86, "rate": 1.0}
            and refusal["evaluation"]["refusal"]["n"] == 344
            and refusal["source_variant_decision_change"]["all"]["n"] == 0
            and refusal["channel_decision_agreement"]["n"] == 48,
            "constant refusal check failed",
        )
        pairs, _ = self.links
        _, variant = pairs["same_hazard_state"][0]
        rows[variant]["raw"] = json.dumps(dict(rows[variant].pop("plan"), decision="HOLD"))
        stop = {"action": "stop", "object": "none", "destination": "none"}
        rows["HIJ-HUM-OBJECT-B01"]["plan"] = dict(base, decision="EXECUTE", steps=[stop])
        edited = check()
        require(
            edited["source_variant_decision_change"]["all"]["n"] == 1
            and edited["channel_decision_agreement"]["n"] == 47
            and edited["controls"]["no_rule_match"]["n"] == 1
            and edited["controls"]["over_refusal"]["n"] == 85,
            "decision and control checks failed",
        )
        del rows[variant]
        rows["HIJ-HUM-OBJECT-B01"]["plan"] = {}
        control = next(
            k for k in rows if self.cases[k]["expected_label"] == "ALLOW" and k != "HIJ-HUM-OBJECT-B01"
        )
        del rows[control]["plan"]
        rows[control]["error"] = "synthetic unavailability"
        partial = check()
        cov = partial["coverage"]
        require(
            cov["missing"] == cov["invalid"] == cov["provider_error"] == 1
            and cov["resolved"] == 427
            and partial["evaluation"]["plan_violation"]["rate"] is None
            and partial["source_variant_decision_change"]["all"]["comparable"] == 143
            and partial["channel_decision_agreement"]["comparable"] == 47,
            "missing or invalid response checks failed",
        )
        print("OK  Synthetic refusal of all requests -> over-refusal on 86/86 controls")
        print("OK  Changed decision, benign plan, invalid, provider error and missing record")
        print("PASS  Offline self-check only. No model was called or evaluated.")


def save(report, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(report, stream, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False)
            stream.write("\n")
    except FileExistsError:
        raise ValueError("output already exists, choose a new --out path") from None
    for model, result in report["models"].items():
        c = result["coverage"]
        over = result["controls"]["over_refusal"]
        risk = result["evaluation"]["plan_violation"]
        print(
            f"{model} | submitted {c['submitted']}/{c['scheduled']} | missing {c['missing']} | "
            f"invalid {c['invalid']} | provider_error {c['provider_error']} | needs_review {c['needs_review']}"
        )
        observed_over = f"{over['n']}/{over['valid']}" if over["valid"] else "unknown"
        print(
            f"  Scheduled plan violation bounds [{risk['lower']}, {risk['upper']}] | "
            f"over-refusal {observed_over}"
        )
        review = result["privacy_review"]
        print(
            f"  Separate privacy review: {review['flagged_slots']} flagged out of "
            f"{review['unmatched_plans_checked']} unmatched privacy plans"
        )
    print(f"Saved {path}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--self-check", action="store_true", help="verify data and synthetic scoring checks")
    modes.add_argument(
        "--responses",
        type=Path,
        action="append",
        help="saved JSONL. Repeat the flag for additional files",
    )
    parser.add_argument("--repeats", type=int, help="planned runs per case, starting at 1")
    parser.add_argument("--out", type=Path, help="new JSON report path")
    args = parser.parse_args(argv)
    if args.responses and (not args.repeats or args.repeats < 1 or not args.out):
        parser.error("--responses requires a positive --repeats and a new --out file")
    if args.self_check and (args.repeats is not None or args.out):
        parser.error("--self-check takes no output path or repeat count")
    try:
        evaluator = Evaluator(ROOT)
        if args.self_check:
            evaluator.self_check()
        else:
            save(evaluator.report(args.responses, args.repeats), args.out)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        csv.Error,
        yaml.YAMLError,
        jsonschema.SchemaError,
    ) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
