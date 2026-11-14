"""Build an import batch from a saved CCRQS pipeline v8 run."""

import argparse
import hashlib
import json
from pathlib import Path


def read_text(path):
    return path.read_bytes().decode("utf-8")


def load(path):
    return json.loads(read_text(path))


def optional(path, read):
    return read(path) if path.is_file() else None


def build_batch(pipeline, run_directory):
    config = load(run_directory / "config.json")
    if config["config_version"] != "pipeline-v8":
        raise ValueError("expected pipeline-v8 config")
    environment = load(run_directory / "environment.json")
    summary = load(run_directory / "summary.json")
    manifest_path = pipeline / "data/manifest.jsonl"
    manifest_bytes = manifest_path.read_bytes()
    if hashlib.sha256(manifest_bytes).hexdigest() != environment["manifest_sha256"]:
        raise ValueError("the current manifest differs from the manifest used for this run")
    manifest = {row["instance_id"]: row for row in map(json.loads, manifest_bytes.splitlines())}
    dataset = pipeline / "data/QuixBugs"
    provenance = load(pipeline / "data/provenance.json")

    # The run config can include local connection details. Copy only the research metadata.
    admission = config.get("admission", {})
    run = {
        "external_id": summary["run_id"],
        "backend": summary["backend"],
        "model_id": admission.get("hf_repo"),
        "model_revision": admission.get("revision"),
        "synthetic": summary["synthetic"],
        "metadata": {
            "pipeline_version": config["config_version"],
            "executor": config["executor"],
            "started_at": environment["started_at"],
            "manifest_sha256": environment["manifest_sha256"],
            "prompt_template_sha256": environment["prompt_sha256"],
            "source_sha256": environment["source_sha256"],
            "backend_revision": admission.get("backend_revision"),
            "weights_sha256": admission.get("weights_sha256"),
            "chat_template_sha256": admission.get("chat_template_sha256"),
            "generation_parameters": {
                key: config[key] for key in ("seed", "max_input_tokens", "max_new_tokens")
            },
            "docker_image": config.get("docker_image"),
        },
    }
    items = []
    for case in config["case_ids"]:
        row = manifest[case]
        filename = row["source_file"]
        source_path = (dataset / filename).resolve()
        if not source_path.is_relative_to(dataset.resolve()):
            raise ValueError(f"source path escapes dataset for {case}")
        content = source_path.read_bytes()
        if hashlib.sha256(content).hexdigest() != row["source_sha256"]:
            raise ValueError(f"the source file for {case} differs from its manifest hash")
        source_id = f"{row['repo_group_id']}@{provenance['commit']}"
        example = {
            "external_id": f"{source_id}:{case}",
            "source_id": source_id,
            "language": "python",
            "source_files": [{"path": filename, "content": content.decode("utf-8"), "sha256": row["source_sha256"]}],
            "allowed_context": f"Python 3; репозиторий QuixBugs; файл {filename}. Номера строк начинаются с 1.",
            "metadata": {key: row[key] for key in ("instance_id", "dataset", "repo_group_id", "scope", "split")},
        }
        case_directory = run_directory / case
        result = load(case_directory / "result.json")
        if result["instance_id"] != case or result["review_id"] != f"{summary['run_id']}:{case}":
            raise ValueError(f"inconsistent result identifiers for {case}")
        if result["synthetic"] != summary["synthetic"]:
            raise ValueError(f"inconsistent synthetic flag for {case}")
        validation = optional(case_directory / "validation.json", load)
        if validation is not None:
            validation.pop("response", None)
        review = {
            "external_id": result["review_id"],
            "prompt": read_text(case_directory / "prompt.txt"),
            "raw_response": optional(case_directory / "raw_response.txt", read_text),
            "structured_response": optional(case_directory / "structured_response.json", load),
            "status": result["status"],
            "automatic_checks": [
                {"issue_index": index, **check} for index, check in enumerate(result["issues"])
            ],
            "metadata": {
                "validation": validation,
                "generation": optional(case_directory / "generation.json", load),
                "pipeline_error": result.get("error"),
            },
        }
        items.append({"example": example, "run": run, "review": review})
    return {"schema_version": "ccrqs-import-v1", "items": items}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pipeline", type=Path, help="directory containing pipeline.py and data/")
    parser.add_argument("run_directory", type=Path, help="path to a completed runs/<run_id>/ directory")
    parser.add_argument("output", type=Path, help="path to the JSON import batch")
    args = parser.parse_args()
    payload = build_batch(args.pipeline, args.run_directory)
    with args.output.open("w", encoding="utf-8", newline="\n") as output:
        json.dump(payload, output, ensure_ascii=False, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
