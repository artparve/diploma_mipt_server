"""Run and validate local Ollama reviews, one model at a time."""

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
from http.client import HTTPException
import json
import os
from pathlib import Path
from statistics import median
import time
from urllib import error, request

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent
RESPONSE_DIR = ROOT / "reviews"
API = "http://127.0.0.1:11434"
DEFAULT_MODELS = ("qwen2.5-coder:3b", "gemma4:12b")
MAX_ATTEMPTS = 2  # The CCRQS protocol permits one infrastructure retry.
RETRY_DELAY_SECONDS = 3
OUTPUT_FORMAT = "json_schema"
OPTIONS = {
    "temperature": 0,
    "seed": 42,
    "repeat_penalty": 1.0,
    "num_ctx": 6144,
    "num_predict": 900,
    "num_thread": 8,
}


def digest(data):
    return sha256(data).hexdigest()


def json_bytes(doc):
    return (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode()


def save(path, doc):
    data = json_bytes(doc)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def write_progress(path, model=None, case=None):
    if path is None:
        return
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(f"{model or '—'} - {case or '—'}\n", encoding="utf-8")
    temporary.replace(path)


def call(path, body=None):
    if body is None:
        req = request.Request(API + path)
    else:
        req = request.Request(
            API + path,
            data=json_bytes(body),
            headers={"Content-Type": "application/json"},
        )
    with request.urlopen(req, timeout=600) as response:
        return json.load(response)


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def transport_failure(status, message, retryable):
    return {"status": status, "errors": [message], "retryable": retryable}


def get_review(body, validator, example):
    try:
        response = call("/api/chat", body)
    except error.HTTPError as exc:
        return {"validation": transport_failure("http_error", str(exc), 500 <= exc.code < 600)}
    except (error.URLError, OSError, HTTPException, ValueError) as exc:
        return {"validation": transport_failure("infrastructure_error", str(exc), True)}

    message = response.get("message") if isinstance(response, dict) else None
    raw = message.get("content") if isinstance(message, dict) else None
    if not isinstance(raw, str) or response.get("done") is not True:
        return {"api_response": response, "validation": transport_failure(
            "infrastructure_error", "Ollama returned an incomplete response", True
        )}
    if response.get("model") != body["model"]:
        return {"api_response": response, "raw_response": raw, "validation": transport_failure(
            "unexpected_model", "Ollama returned a different model tag", False
        )}

    structured, validation = parse_response(raw, validator, example)
    validation["finish_reason"] = response.get("done_reason")
    validation["canonical_format_valid"] = validation["status"] == "valid"
    if response.get("done_reason") == "length":
        validation.update(
            status="truncated",
            errors=[*validation["errors"], "output token budget exhausted"],
            canonical_format_valid=False,
        )
    return {"api_response": response, "raw_response": raw,
            "structured_response": structured, "validation": validation}


def reject_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key: {key}")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(f"non-JSON constant: {value}")


def parse_response(raw, validator, example):
    stripped = raw.strip()
    fenced = stripped.startswith("```json\n") and stripped.endswith("\n```")
    if fenced:
        stripped = stripped[len("```json\n") : -len("\n```")]
    try:
        data = json.loads(
            stripped, object_pairs_hook=reject_duplicates, parse_constant=reject_constant
        )
    except (ValueError, RecursionError) as exc:
        return None, {"status": "invalid_json", "errors": [str(exc)]}
    errors = [item.message for item in validator.iter_errors(data)]
    if errors:
        return None, {"status": "invalid_schema", "errors": errors}
    if len(data["issues"]) > 1 or any(
        issue["category"] not in {"functional", "runtime"} for issue in data["issues"]
    ):
        return data, {"status": "invalid_pilot_constraints", "errors": [
            "this pilot allows at most one finding in the functional or runtime category"
        ]}
    for issue in data["issues"]:
        if issue["file"] != example["path"]:
            errors.append(f"unexpected file: {issue['file']}")
        if not (
            example["line_start"] <= issue["line_start"] <= issue["line_end"] <= example["line_end"]
        ):
            errors.append("line range outside the shown source")
    return data, {
        "status": "invalid_location" if errors else "fenced_json" if fenced else "valid",
        "errors": errors,
    }


def render_prompt(template, example):
    source = "\n".join(
        f"{number:4} | {line}"
        for number, line in enumerate(example["code"].splitlines(), example["line_start"])
    )
    return template.format(project=example["project"], path=example["path"], code=source)


def case_output_schema(schema, example):
    """Apply the existing pilot constraints to this case's generation schema."""
    schema = deepcopy(schema)
    issues = schema["properties"]["issues"]
    issues["maxItems"] = 1
    fields = issues["items"]["properties"]
    fields["category"]["enum"] = ["functional", "runtime"]
    fields["file"]["const"] = example["path"]
    for field in ("line_start", "line_end"):
        fields[field].update(minimum=example["line_start"], maximum=example["line_end"])
    return schema


def run_case(output, metadata, example, template, validator, *, progress_file=None):
    example_id = example["example_id"]
    path = output / (example_id + ".json")
    prompt = render_prompt(template, example)
    schema = case_output_schema(validator.schema, example)
    record = {
        "example_id": example_id, "review_id": f"{metadata['run_id']}:{example_id}",
        "run_id": metadata["run_id"], "prompt": prompt,
        "prompt_sha256": digest(prompt.encode()), "format_sha256": digest(json_bytes(schema)),
        "attempts": [],
    }
    if path.exists():
        saved = json.loads(path.read_bytes())
        if any(saved[key] != record[key] for key in ("review_id", "prompt_sha256", "format_sha256")):
            raise ValueError(f"{path} belongs to a different case or prompt")
        record = saved
    attempts = record["attempts"]
    if len(attempts) > MAX_ATTEMPTS:
        raise ValueError(f"{path} exceeds the protocol's attempt limit")
    if attempts and attempts[-1]["validation"]["status"] == "in_progress":
        attempts[-1]["validation"] = transport_failure(
            "interrupted", "the previous process exited before saving a response", True
        )
        attempts[-1]["finished_at"] = timestamp()
        record["validation"] = attempts[-1]["validation"]
        save(path, record)

    body = {
        "model": metadata["model_id"], "messages": [{"role": "user", "content": prompt}],
        "stream": False, "options": OPTIONS, "format": schema,
    }
    if metadata["thinking"] is False:
        body["think"] = False
    while len(attempts) < MAX_ATTEMPTS and (
        not attempts or attempts[-1]["validation"].get("retryable", False)
    ):
        if attempts:
            time.sleep(RETRY_DELAY_SECONDS)
        attempt = {"number": len(attempts) + 1, "started_at": timestamp(),
                   "validation": {"status": "in_progress"}}
        attempts.append(attempt)
        record["validation"] = attempt["validation"]
        save(path, record)
        write_progress(progress_file, metadata["model_id"], example_id)
        attempt.update(get_review(body, validator, example), finished_at=timestamp())
        for key in ("api_response", "raw_response", "structured_response", "validation"):
            record[key] = attempt.get(key)
        save(path, record)
        print(f"{metadata['model_id']} {example_id} attempt {len(attempts)}/{MAX_ATTEMPTS}"
              f" {record['validation']['status']}", flush=True)
    return record


def run_model(model, runtime, examples, template, validator, fingerprints, response_dir=RESPONSE_DIR,
              *, progress_file=None):
    tag = model["name"]
    folder = tag.replace(":", "-").replace("/", "-")
    run_id = f"{folder}-{fingerprints['prompt_template_sha256'][:12]}-{OUTPUT_FORMAT}"
    output = response_dir / folder
    output.mkdir(exist_ok=True)
    metadata = {
        "run_id": run_id, "backend": "ollama", "runtime": runtime,
        "model_id": tag, "model_digest": model["digest"], "model_details": model["details"],
        **fingerprints, "options": OPTIONS,
        "thinking": False if "thinking" in model.get("capabilities", []) else None,
        "retry_policy": {"max_attempts": MAX_ATTEMPTS, "retry_delay_seconds": RETRY_DELAY_SECONDS,
                         "retry_received_model_output": False},
        "synthetic": False,
    }
    run_file = output / "run.json"
    if run_file.exists() and json.loads(run_file.read_bytes()) != metadata:
        raise ValueError(f"{run_file} contains a different run configuration")
    save(run_file, metadata)
    print(f"Starting {tag} on {len(examples)} examples", flush=True)
    records = [run_case(output, metadata, example, template, validator, progress_file=progress_file)
               for example in examples]
    timings = []
    counts = {}
    retried = raw_responses = patches = 0
    for row in records:
        status = row["validation"]["status"]
        counts[status] = counts.get(status, 0) + 1
        retried += len(row["attempts"]) > 1
        raw_responses += bool((row.get("raw_response") or "").strip())
        if status in {"valid", "fenced_json"}:
            patches += any(issue["proposed_patch"] for issue in row["structured_response"]["issues"])
        duration = (row.get("api_response") or {}).get("total_duration")
        if isinstance(duration, (int, float)):
            timings.append(duration / 1e9)
    return {
        "cases": len(records), "raw_responses": raw_responses, "status_counts": counts,
        "attempts": sum(len(row["attempts"]) for row in records), "retried_cases": retried,
        "validated_responses_with_patch": patches,
        "median_seconds": round(median(timings), 2) if timings else None,
        "run_manifest": str(run_file.relative_to(response_dir)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="*", default=DEFAULT_MODELS,
                        help="Ollama model tags to run in order")
    parser.add_argument("--output", type=Path, default=RESPONSE_DIR)
    parser.add_argument("--progress-file", type=Path, help="write the current model and case to this file")
    args = parser.parse_args()
    dataset_bytes = (ROOT / "examples.jsonl").read_bytes()
    examples = [json.loads(line) for line in dataset_bytes.splitlines()]
    template = (ROOT / "prompt.txt").read_text(encoding="utf-8")
    schema_bytes = (ROOT / "review_response_v4.schema.json").read_bytes()
    validator = Draft202012Validator(json.loads(schema_bytes))
    fingerprints = {
        "example_manifest_sha256": digest(dataset_bytes), "prompt_template_sha256": digest(template.encode()),
        "response_schema_sha256": digest(schema_bytes), "response_format": OUTPUT_FORMAT,
    }
    run_ids = {tag.replace(":", "-").replace("/", "-") for tag in args.models}
    if len(run_ids) != len(args.models) or run_ids & {"", ".", ".."}:
        parser.error("model tags must resolve to distinct output directories")
    descriptor = os.open(ROOT, os.O_RDONLY)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("a review process is already running for this dataset")
        installed = {row["name"]: row for row in call("/api/tags")["models"]}
        for tag in args.models:
            if tag not in installed:
                parser.error(f"model is not installed: {tag}")
        runtime = call("/api/version")
        args.output.mkdir(parents=True, exist_ok=True)
        summary = {"examples": len(examples), **fingerprints,
                   "model_order": list(args.models), "runs": {}}
        for tag in args.models:
            summary["runs"][tag] = run_model(
                installed[tag], runtime, examples, template, validator, fingerprints, args.output,
                progress_file=args.progress_file,
            )
            save(args.output / "summary.json", summary)
    finally:
        os.close(descriptor)


if __name__ == "__main__":
    main()
