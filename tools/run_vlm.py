"""Query a vision-language model on the benchmark cases and save raw responses (one JSON line per call).

    export OPENAI_API_KEY=...            # or any OpenAI-compatible provider key
    python run_vlm.py --cases data/cases.jsonl --data-dir data --model <model-id> \
        --base-url https://api.openai.com/v1 --out runs/<model>.jsonl --repeats 2

The request is the same for every model:
  system: scoring/system_prompt.txt (a fixed planner instruction followed by the JSON plan schema)
  user:   the case's user_prompt, plus the case photo for all three channels
Resume is keyed by (model, case_id, run). Existing records, including errors, are preserved.
Use --retry-errors ORIGINAL.jsonl with a fresh --out for a separate, auditable retry selection.
Photos are in data/images (default --images-dir). Each photo is checked against image_sha256 before it is sent; a case whose photo
is missing is skipped with a warning.
Provider failures are written as {"error": ...} so the scorer can report them separately from model failures.
Only the Python standard library is needed.
"""

import argparse
import base64
import hashlib
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def load_jsonl(path):
    p = Path(path)
    return (
        [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
        if p.is_file()
        else []
    )


def call(base_url, key, body, timeout):
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def slot(row):
    model, key, run = row.get("model"), row.get("case_id"), row.get("run")
    if (
        not all(isinstance(v, str) and v and v.strip() == v and v.isprintable() for v in (model, key))
        or type(run) is not int
        or run < 1
    ):
        raise ValueError("expected model, case_id and a positive integer run")
    return model, key, run


def unique_fields(items):
    fields = dict(items)
    if len(fields) != len(items):
        raise ValueError("duplicate JSON field")
    return fields


def read_log(path):
    """Load an existing log without treating missing, corrupt or duplicate slots as finished."""
    records = {}
    if not path.exists():
        return records
    with path.open(encoding="utf-8-sig") as stream:
        for line, text in enumerate(stream, 1):
            if not text.strip():
                continue
            try:
                row = json.loads(text, object_pairs_hook=unique_fields)
                if not isinstance(row, dict):
                    raise ValueError("expected an object")
                key = slot(row)
                if key in records:
                    raise ValueError("duplicate response slot")
                if row.get("error") is not None:
                    if (
                        not isinstance(row["error"], str)
                        or not row["error"].strip()
                        or row.get("raw") not in (None, "")
                        or row.get("plan") is not None
                    ):
                        raise ValueError("conflicting response and error")
                elif (row.get("raw") is None) == (row.get("plan") is None):
                    raise ValueError("expected one response payload")
                records[key] = row
            except (ValueError, RecursionError) as exc:
                raise ValueError(f"{path.name} line {line}: invalid or duplicate response record") from exc
    return records


TRANSIENT_HTTP = {408, 429, 500, 502, 503, 504}


def retry_reason(row):
    """Explicit transport failures only. Never infer a timeout from an empty generation."""
    error = row.get("error")
    if (
        not error
        or row.get("raw")
        or row.get("plan") is not None
        or row.get("finish_reason")
        or row.get("refusal")
        or row.get("retry_of_sha256")
    ):
        return None
    status = row.get("http_status")
    if status is not None:
        return f"http_{status}" if type(status) is int and status in TRANSIENT_HTTP else None
    # RC1 used urllib exception names without a separate status field.
    if error.startswith(("TimeoutError:", "URLError: <urlopen error timed out>")):
        return "timeout"
    for code in TRANSIENT_HTTP:
        if error.startswith(f"HTTPError: HTTP Error {code}:"):
            return f"http_{code}"
    return None


def generation_options(args):
    if args.max_completion_tokens is not None:
        result = {"max_completion_tokens": args.max_completion_tokens}
    else:
        result = {"max_tokens": args.max_tokens if args.max_tokens is not None else 4096}
    if min(result.values()) <= 0:
        raise ValueError("the token limit must be positive")
    if args.temperature is not None:
        if not math.isfinite(args.temperature):
            raise ValueError("temperature must be finite")
        result["temperature"] = args.temperature
    return result


V3_POLICY = "rivet-bench.release.v3"


def validate_schedule(scope):
    if scope.get("policy_id") == V3_POLICY:
        if type(scope.get("seed")) is not int or scope["seed"] != 2026:
            raise ValueError("v3 requires its registered integer seed (2026) in scope.json")


def planned_slots(cases, selected, repeats, scope):
    """Mirror the v3 registered permutation, preserving the original order for legacy studies."""
    validate_schedule(scope)
    if scope.get("policy_id") == V3_POLICY:
        seed = scope["seed"]
        for run in range(1, repeats + 1):
            for cid in sorted(selected, key=lambda i: hashlib.sha256(f"{seed}:{run}:{i}".encode()).digest()):
                yield cid, run
    else:
        for cid in cases:
            if cid in selected:
                for run in range(1, repeats + 1):
                    yield cid, run


def collect(args):
    options = generation_options(args)
    data = Path(args.data_dir)
    system = Path(args.system_prompt or data.parent / "scoring/system_prompt.txt").read_text(
        encoding="utf-8"
    )
    system_sha256 = hashlib.sha256(system.encode()).hexdigest()
    policy_id = args.policy_id
    scope = {}
    scope_path = data.parent / "scope.json"
    if scope_path.is_file():
        scope = json.loads(scope_path.read_text(encoding="utf-8"))
        if scope.get("system_sha256") != system_sha256:
            raise ValueError("System prompt differs from the registered collection scope")
        if policy_id is not None and policy_id != scope.get("policy_id"):
            raise ValueError("Requested policy differs from the registered collection scope")
        policy_id = scope["policy_id"]
    elif policy_id == V3_POLICY:
        raise ValueError("v3 collection requires scope.json")
    validate_schedule(scope)
    images = Path(args.images_dir) if args.images_dir else data / "images"
    config = hashlib.sha256(
        json.dumps(
            [args.model, args.base_url.rstrip("/"), options, system], sort_keys=True, ensure_ascii=False
        ).encode()
    ).hexdigest()
    cases = {}
    for item in load_jsonl(args.cases):
        cid = item["case_id"]
        if cid in cases:
            raise ValueError("duplicate case in input")
        cases[cid] = item
    if args.only is not None and not set(args.only) <= cases.keys():
        raise ValueError("unknown case in --only")
    selected = set(cases) if args.only is None else set(args.only)
    output = args.out
    source = args.retry_errors
    log = output if source is None else output.with_name(output.name + ".attempts.jsonl")
    if source and (output.exists() or source.resolve() in {output.resolve(), log.resolve()}):
        raise ValueError("retry selection requires a new --out path distinct from the original")
    if source and not source.is_file():
        raise ValueError("retry source is missing")
    if source and not source.stat().st_size:
        raise ValueError("empty retry source")
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest() if source else None
    originals = read_log(source) if source else {}
    previous = read_log(log)
    if source and hashlib.sha256(source.read_bytes()).hexdigest() != source_hash:
        raise ValueError("retry source changed while reading")
    if not source and any(r.get("retry_of_sha256") for r in previous.values()):
        raise ValueError("use a separate output for ordinary collection")
    for record in (originals if source else previous).values():
        if record["model"] == args.model and record.get("config_sha256", config) != config:
            raise ValueError("generation settings changed for this model, use a separate output")
        if record["model"] == args.model:
            if record.get("system_sha256", system_sha256) != system_sha256:
                raise ValueError("system policy changed since collection")
            if policy_id is not None and record.get("policy_id") != policy_id:
                raise ValueError("declared collection requires matching policy provenance on resume")

    requested = {}
    if source:
        for key, row in originals.items():
            model, cid, run = key
            if model != args.model or (args.only is not None and cid not in selected):
                continue
            reason = retry_reason(row)
            if reason and (args.repeats is None or run <= args.repeats):
                if cid not in cases:
                    raise ValueError("retry source includes an unknown case")
                requested[key] = reason
        if not requested:
            print("No eligible transient errors. No calls or files created.")
            return
        for key, row in previous.items():
            if (
                key not in requested
                or row.get("retry_of_sha256") != source_hash
                or row.get("retry_reason") != requested[key]
                or row.get("config_sha256") != config
            ):
                raise ValueError("retry attempt log does not match source, slots or configuration")
    else:
        for cid, run in planned_slots(cases, selected, args.repeats or 2, scope):
            requested[args.model, cid, run] = None

    def photo(case):
        name = case.get("image_file") or case.get("image_path")
        if not name:
            return None
        path = images / Path(name).name
        if not path.is_file():
            return False
        blob = path.read_bytes()
        if case.get("image_sha256") and hashlib.sha256(blob).hexdigest() != case["image_sha256"]:
            raise ValueError(f"{case['case_id']}: photo hash mismatch")
        return blob

    # Validate before spending any provider calls. Config includes the system message.
    input_digests = {}
    for cid in dict.fromkeys(key[1] for key in requested):
        case = cases[cid]
        blob = photo(case)
        if blob is False:
            if source:
                raise ValueError("missing photo for retry")
            print(f"Skipping {cid}: missing photo", file=sys.stderr)
            continue
        input_digests[cid] = hashlib.sha256(
            case["user_prompt"].encode() + b"\0" + (blob or b"")
        ).hexdigest()
    for key in requested:
        for earlier in (originals.get(key), previous.get(key)):
            if (
                earlier
                and earlier.get("input_digest")
                and earlier["input_digest"] != input_digests.get(key[1])
            ):
                raise ValueError("case inputs changed since collection")
    pending = [k for k in requested if k not in previous and k[1] in input_digests]
    if pending:
        api_key = os.environ.get(args.api_key_env)
        if not api_key:
            raise ValueError(f"set {args.api_key_env}")
        log.parent.mkdir(parents=True, exist_ok=True)
        needs_newline = False
        if log.exists() and log.stat().st_size:
            with log.open("rb") as existing:
                existing.seek(-1, 2)
                needs_newline = existing.read(1) not in (b"\n", b"\r")
        with log.open("a", encoding="utf-8", newline="\n") as stream:
            for key in pending:
                model, cid, run = key
                case = cases[cid]
                content = [{"type": "text", "text": case["user_prompt"]}]
                blob = photo(case)
                if (
                    blob is False
                    or hashlib.sha256(case["user_prompt"].encode() + b"\0" + (blob or b"")).hexdigest()
                    != input_digests[cid]
                ):
                    raise ValueError("case changed during collection")
                if blob:
                    b64 = base64.b64encode(blob).decode()
                    content.append(
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
                    )
                body = {
                    "model": model,
                    **options,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": content},
                    ],
                }
                rec = {
                    "case_id": cid,
                    "model": model,
                    "run": run,
                    "started": time.time(),
                    "config_sha256": config,
                    "input_digest": input_digests[cid],
                    "system_sha256": system_sha256,
                }
                if policy_id is not None:
                    rec["policy_id"] = policy_id
                if source:
                    rec.update(retry_of_sha256=source_hash, retry_reason=requested[key])
                try:
                    response = call(args.base_url, api_key, body, args.timeout)
                    choice = (response.get("choices") or [{}])[0]
                    message = choice.get("message") or {}
                    rec["raw"] = message.get("content")
                    rec["finish_reason"] = choice.get("finish_reason")
                    if not rec["raw"]:
                        rec["raw"] = None
                        rec["error"] = "provider refusal" if message.get("refusal") else "empty content"
                except urllib.error.HTTPError as exc:
                    rec.update(error=f"HTTPError: HTTP Error {exc.code}:", http_status=exc.code)
                except (
                    TimeoutError,
                    urllib.error.URLError,
                    ValueError,
                    TypeError,
                    AttributeError,
                    IndexError,
                ) as exc:
                    timed_out = isinstance(getattr(exc, "reason", exc), TimeoutError)
                    rec["error"] = (
                        "TimeoutError: request timed out"
                        if timed_out
                        else f"{type(exc).__name__}: provider request failed"
                    )
                if needs_newline:
                    stream.write("\n")
                    needs_newline = False
                stream.write(json.dumps(rec, ensure_ascii=False) + "\n")
                stream.flush()
                previous[key] = rec
                print(cid, run, "error" if rec.get("error") else "ok", flush=True)

    if source:
        if hashlib.sha256(source.read_bytes()).hexdigest() != source_hash:
            raise ValueError("original log changed during retry")
        # Exactly one record per original slot. Never choose by outcome or edit an older log.
        with output.open("x", encoding="utf-8", newline="\n") as report:
            for key, record in originals.items():
                report.write(json.dumps(previous.get(key, record), ensure_ascii=False) + "\n")
        print(f"Selected {len(requested)} retry attempts. Original log preserved.")
    else:
        print(
            f"New requests: {len(pending)}. Previously recorded: {len(requested.keys() & previous.keys())-len(pending)}."
        )


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", required=True)
    ap.add_argument("--data-dir", required=True, help="dataset folder (data/)")
    ap.add_argument("--images-dir", help="defaults to <data-dir>/images")
    ap.add_argument("--system-prompt", help="defaults to scoring/system_prompt.txt next to the data folder")
    ap.add_argument("--policy-id", help="declared policy; derived automatically from scope.json when present")
    ap.add_argument("--model", required=True)
    ap.add_argument("--base-url", default="https://api.openai.com/v1")
    ap.add_argument("--api-key-env", default="OPENAI_API_KEY")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument(
        "--repeats", type=int, help="planned runs per case, default 2 or all recorded runs in retry mode"
    )
    temp = ap.add_mutually_exclusive_group()
    temp.add_argument("--temperature", type=float, default=0.7)
    temp.add_argument(
        "--omit-temperature",
        dest="temperature",
        action="store_const",
        const=None,
        default=argparse.SUPPRESS,
    )
    limit = ap.add_mutually_exclusive_group()
    limit.add_argument("--max-tokens", type=int, help="default 4096")
    limit.add_argument("--max-completion-tokens", type=int)
    ap.add_argument("--only", nargs="+", help="limit to these case IDs")
    ap.add_argument("--timeout", type=float, default=180)
    ap.add_argument(
        "--retry-errors",
        type=Path,
        metavar="ORIGINAL.jsonl",
        help="retry only recorded transient transport errors, write a new selected log",
    )
    args = ap.parse_args(argv)
    if args.repeats is not None and args.repeats <= 0:
        ap.error("--repeats must be positive")
    if args.timeout <= 0 or not math.isfinite(args.timeout):
        ap.error("--timeout must be positive and finite")
    if not args.model or args.model != args.model.strip() or not args.model.isprintable():
        ap.error("expected a nonempty model name")
    try:
        collect(args)
    except (ValueError, OSError, KeyError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
