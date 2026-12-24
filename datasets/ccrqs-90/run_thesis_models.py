"""Run each thesis code-review model on CCRQS 90 and then check its patches."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from run_reviews import API, OPTIONS, ROOT, call, digest, save, timestamp, write_progress


# The four authors selected for the main study, then the remaining Table 4 candidates.
MODELS = (
    "qwen2.5-coder:7b-instruct-q4_K_M",
    "qwen2.5-coder:14b-instruct-q4_K_M",
    "qwen3.5:4b-q4_K_M",
    "ministral-3:8b-instruct-2512-q4_K_M",
    "granite4.1:8b-q4_K_M",
    "phi4-mini:3.8b-q4_K_M",
    "gemma4:e4b-it-q4_K_M",
    "huihui_ai/qwen3.5-abliterated:4B",
    "huihui_ai/gemma-4-abliterated:e4b",
)


def stage(command, log, *, timeout=None, check=True):
    with log.open("ab") as output:
        subprocess.run(command, cwd=ROOT, env=os.environ | {"OLLAMA_HOST": API},
                       stdout=output, stderr=subprocess.STDOUT, timeout=timeout, check=check)


def ensure_model(ollama, tag, log):
    if any(entry["name"] == tag for entry in call("/api/tags")["models"]):
        return
    for attempt in range(2):
        try:
            stage([ollama, "pull", tag], log, timeout=7200)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == 1:
                raise
            time.sleep(10)
        else:
            return


def preflight(repos):
    manifest = json.loads((ROOT / "dataset.json").read_bytes())
    if manifest["dataset_id"] != "ccrqs-90-v1" or manifest["example_count"] != 90:
        raise ValueError("this runner expects CCRQS 90")
    for name, expected in manifest["sha256"].items():
        if digest((ROOT / name).read_bytes()) != expected:
            raise ValueError(f"different dataset input: {name}")
    for project in manifest["projects"]:
        subprocess.run(["git", "-C", str(repos / project), "rev-parse", "--git-dir"],
                       stdout=subprocess.DEVNULL, check=True, timeout=10)
    ollama = shutil.which("ollama") or "/snap/bin/ollama"
    if not os.access(ollama, os.X_OK):
        raise FileNotFoundError("Ollama executable not found")
    images = {name: data["image"] for name, data in manifest["test_environments"].items()}
    image_ids = {
        name: subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", image],
                                      text=True, timeout=30).strip()
        for name, image in images.items()
    }
    plan = {"dataset": manifest["dataset_id"], "dataset_sha256": manifest["sha256"]["examples.jsonl"],
            "schema_sha256": manifest["sha256"]["review_response_v4.schema.json"],
            "prompt_sha256": manifest["sha256"]["prompt.txt"], "models": list(MODELS), "options": OPTIONS,
            "ollama": call("/api/version"), "test_image_ids": image_ids}
    return ollama, images, plan


def run_queue(repos, output):
    ollama, images, plan = preflight(repos)
    state_path = output / "batch.json"
    progress_file = output / "current.txt"
    progress_args = ["--progress-file", str(progress_file)]
    state = json.loads(state_path.read_bytes()) if state_path.exists() else {"plan": plan, "models": {}}
    if state["plan"] != plan:
        raise ValueError("existing batch has different inputs or runtime")
    python = [sys.executable, "-B", "-u"]
    stage([*python, "prepare_fixtures.py", "--repos", str(repos)], output / "prepare.log", timeout=600)
    state["status"] = "running"
    save(state_path, state)

    for tag in MODELS:
        model_dir = output / tag.replace("/", "-").replace(":", "-")
        model_dir.mkdir(exist_ok=True)
        if state["models"].get(tag, {}).get("status") == "completed" and (model_dir / "patch-checks.json").is_file():
            continue
        write_progress(progress_file, tag)
        record = {"status": "running", "stage": "pull", "started_at": timestamp()}
        state["models"][tag] = record
        save(state_path, state)
        try:
            ensure_model(ollama, tag, model_dir / "pull.log")
            record["stage"] = "generation"
            save(state_path, state)
            try:
                stage([*python, "run_reviews.py", "--output", str(model_dir), *progress_args, tag],
                      model_dir / "generation.log")
            finally:
                try:
                    stage([ollama, "stop", tag], model_dir / "generation.log", timeout=30, check=False)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            record["stage"] = "tests"
            save(state_path, state)
            write_progress(progress_file, tag)
            stage([*python, "check_patches.py", "--repos", str(repos), "--reviews", str(model_dir),
                   "--pilot-image", images["pilot-30"], "--image", images["extension-60"], *progress_args],
                  model_dir / "tests.log")
        except (OSError, subprocess.SubprocessError) as exc:
            record.update(status="failed", error=str(exc))
        else:
            record["status"] = "completed"
        record["finished_at"] = timestamp()
        save(state_path, state)

    state["status"] = "completed" if all(row["status"] == "completed" for row in state["models"].values()) else "failed"
    save(state_path, state)
    return int(state["status"] != "completed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "reviews-thesis")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    fd = os.open(output, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("a thesis model queue is already running in this directory")
        progress_file = output / "current.txt"
        write_progress(progress_file)
        try:
            return run_queue(args.repos.resolve(), output)
        finally:
            write_progress(progress_file)
    finally:
        os.close(fd)


if __name__ == "__main__":
    raise SystemExit(main())
