"""Check whether saved CCRQS patches apply, fix the defect and preserve tests."""

import argparse
import ast
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
from uuid import uuid4
import xml.etree.ElementTree as ET

from run_reviews import ROOT, RESPONSE_DIR, digest, save, write_progress

IMAGE = "ccrqs-extension-verification:py311"
PILOT_IMAGE = "ccrqs-pilot-verification:py311"
TEST_HOME = "/tmp"
TEST_SCRIPT = """
from pathlib import Path
import sys

profile, project, report_name, *selectors = sys.argv[1:]
if profile == "extension-60" and project == "django":
    import runpy
    import xmlrunner
    from django.test.runner import DiscoverRunner

    class TestRunner(xmlrunner.XMLTestRunner):
        def __init__(self, **options):
            super().__init__(output=report_stream, **options)

    DiscoverRunner.test_runner = TestRunner
    sys.path.insert(0, "/workspace/tests")
    sys.argv = ["tests/runtests.py", "--parallel=1", "--verbosity=2", *selectors]
    with open(report_name, "wb") as report_stream:
        try:
            runpy.run_path(sys.argv[0], run_name="__main__")
        except SystemExit as exc:
            code = exc.code
        else:
            code = 0
else:
    import pytest
    options = ["-q", "--tb=short", "-p", "no:cacheprovider", "-p", "pytest_mock",
               "--junitxml=" + report_name]
    if profile == "pilot-30" and project == "tqdm":
        sys.setcheckinterval = sys.setswitchinterval
    elif profile == "extension-60" and project == "black":
        from types import ModuleType

        if Path("src/black/__init__.py").is_file():
            black_version = ModuleType("_black_version")
            black_version.version = "0.0.0+ccrqs"
            sys.modules[black_version.__name__] = black_version
        if Path("tests/optional.py").is_file():
            store = ModuleType("_pytest.store")
            store.StoreKey = pytest.StashKey
            sys.modules[store.__name__] = store
    elif profile == "extension-60" and project == "cookiecutter":
        options.extend(["-o", "addopts="])
    code = pytest.main([*options, *selectors])
report = Path(report_name)
if report.exists():
    print("\\n---CCRQS-JUNIT---")
    print(report.read_text())
raise SystemExit(code)
"""


def git_object(repo, *args):
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], env=os.environ | {"GIT_NO_LAZY_FETCH": "1"},
        stderr=subprocess.PIPE, timeout=30,
    )


def materialize(root, repo, example, reference):
    with tarfile.open(fileobj=io.BytesIO(git_object(repo, "archive", example["buggy_commit"]))) as archive:
        archive.extractall(root, filter="data")
    root.chmod(0o755)
    source = root / example["path"]
    if source.is_symlink() or digest(source.read_bytes()) != example["source_sha256"]:
        raise ValueError("the upstream source differs from the frozen source")
    for path, digest_expected in reference["test_files_sha256"].items():
        contents = git_object(repo, "show", f"{reference['fixed_commit']}:{path}")
        if digest(contents) != digest_expected:
            raise ValueError(f"{path} differs from the frozen test file")
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(contents)
    return source


def apply_patch(root, source, relative_path, patch):
    lines = patch.splitlines()
    if lines and lines[0] == f"diff --git a/{relative_path} b/{relative_path}":
        lines.pop(0)
        if lines and re.fullmatch(r"index [0-9a-f]+\.\.[0-9a-f]+(?: 100(?:644|755))?", lines[0]):
            lines.pop(0)
    if (len(lines) < 3 or lines[:2] != [f"--- a/{relative_path}", f"+++ b/{relative_path}"]
            or not lines[2].startswith("@@ ")):
        raise ValueError("expected a single-file text diff with canonical file headers")
    command = ["git", "-c", "core.safecrlf=false", "apply"]
    env = os.environ | {"GIT_CEILING_DIRECTORIES": str(root.parent), "LC_ALL": "C"}
    options = dict(input=patch, text=True, cwd=root, env=env, capture_output=True, timeout=10)
    inventory = subprocess.run([*command, "--numstat", "-z"], **options, check=True).stdout
    changes = inventory.rstrip("\0").split("\0")
    fields = changes[0].split("\t", 2)
    if len(changes) != 1 or len(fields) != 3 or fields[2] != relative_path:
        raise ValueError("patch must affect only the reviewed Python file")
    before = source.read_bytes()
    check = subprocess.run([*command, "--verbose", "--check"], **options, check=True)
    if "offset" in check.stderr.casefold():
        raise ValueError("patch hunk did not match at the original line number")
    subprocess.run(command, **options, check=True)
    updated = source.read_bytes()
    if updated == before:
        raise ValueError("patch made no change")
    ast.parse(updated, filename=relative_path)


def run_tests(root, image_id, selectors, project, profile, *, scratch_cwd=False):
    container = "ccrqs-patch-" + uuid4().hex
    uid, gid = os.getuid(), os.getgid()
    cmd = ["docker", "run", "--rm", "--name", container, "--pull=never", "--network=none",
           "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=128",
           "--memory=1g", "--cpus=1", "--user", f"{uid}:{gid}",
           "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m", "--workdir", "/tmp" if scratch_cwd else "/workspace",
           "--mount", f"type=bind,source={root},target=/workspace,readonly",
           "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",
           "-e", "PYTHONHASHSEED=0", "-e", "LC_ALL=C.UTF-8", "-e", "TZ=UTC",
           "-e", f"HOME={TEST_HOME}"]
    if profile == "extension-60":
        cmd.extend(["-e", "PYTHONPATH=/workspace:/workspace/src"])
    elif scratch_cwd:
        cmd.extend(["-e", "PYTHONPATH=/workspace"])
    if scratch_cwd:
        selectors = ["/workspace/" + selector for selector in selectors]
    try:
        # Some fixtures clear the environment and exercise expanduser's passwd fallback.
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root.parent) as passwd:
            if uid:
                passwd.write("root:x:0:0:root:/root:/bin/sh\n")
            passwd.write(f"ccrqs:x:{uid}:{gid}:CCRQS test account:{TEST_HOME}:/bin/sh\n")
            passwd.flush()
            os.chmod(passwd.name, 0o644)
            command = [*cmd, "--mount", f"type=bind,source={passwd.name},target=/etc/passwd,readonly",
                       image_id, "python", "-c", TEST_SCRIPT, profile, project, "/tmp/pytest.xml", *selectors]
            result = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=75)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, timeout=15)
        return {"cases": {}, "error": "Docker test process timed out"}
    log, marker, junit = result.stdout.rpartition("\n---CCRQS-JUNIT---\n")
    if not marker:
        return {"cases": {}, "error": (result.stderr or result.stdout)[-4000:],
                "exit_code": result.returncode}
    cases = {}
    for case in ET.fromstring(junit.strip()).iter("testcase"):
        status = next((child.tag for child in case if child.tag in {"failure", "error", "skipped"}), "passed")
        cases[f"{case.get('classname')}::{case.get('name')}"] = status
    return {"cases": cases, "exit_code": result.returncode, "log": log[-7500:],
            "stderr": result.stderr[-3500:]}


def check_test_group(root, image_id, selectors, project, profile, expected, *, scratch_cwd=False):
    first = run_tests(root, image_id, selectors, project, profile, scratch_cwd=scratch_cwd)
    statuses = [first["cases"].get(test) for test in expected]
    if all(status in {"passed", "failure"} for status in statuses):
        return first, statuses
    second = run_tests(root, image_id, selectors, project, profile, scratch_cwd=scratch_cwd)
    second["previous_attempt"] = first
    return second, [second["cases"].get(test) for test in expected]


def verify(example, reference, repo, patch, image_id, *, patch_builder=None):
    metrics = {"A": None, "T": None, "R": None}
    profile = reference["test_profile"]
    scratch_cwd = reference.get("test_scratch_cwd", False)
    try:
        with tempfile.TemporaryDirectory(prefix=".ccrqs-patch-", dir=ROOT.parent) as work:
            root = Path(work)
            source = materialize(root, repo, example, reference)
            try:
                if patch_builder is not None:
                    patch = patch_builder(source.read_bytes(), example, patch)
                apply_patch(root, source, example["path"], patch)
            except (ValueError, SyntaxError, subprocess.CalledProcessError) as exc:
                return {**metrics, "A": 0, "status": "inapplicable_patch",
                        "error": getattr(exc, "stderr", None) or str(exc)}
            metrics["A"] = 1
            targets, target_statuses = check_test_group(
                root, image_id, reference["target_selectors"], example["project"], profile,
                reference["target_tests"], scratch_cwd=scratch_cwd,
            )
            regressions, regression_statuses = check_test_group(
                root, image_id, reference["regression_selectors"], example["project"], profile,
                reference["regression_tests"], scratch_cwd=scratch_cwd,
            )
    except (OSError, ValueError, subprocess.SubprocessError, ET.ParseError, tarfile.TarError) as exc:
        return {**metrics, "status": "infrastructure_error",
                "error": str(getattr(exc, "stderr", None) or exc)}

    if all(status in {"passed", "failure"} for status in target_statuses):
        metrics["T"] = int(all(status == "passed" for status in target_statuses))
    if all(status in {"passed", "failure"} for status in regression_statuses):
        metrics["R"] = regression_statuses.count("passed") / len(regression_statuses)
    complete = metrics["T"] is not None and metrics["R"] is not None
    return {**metrics, "status": "checked" if complete else "infrastructure_error",
            "target_results": targets, "regression_results": regressions}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos", type=Path, required=True,
                        help="parent directory of the local Git clones, named by dataset project")
    parser.add_argument("--image", default=IMAGE, help="Docker image for the extension tasks")
    parser.add_argument("--pilot-image", default=PILOT_IMAGE, help="Docker image for Pilot 30 tasks")
    parser.add_argument("--reviews", type=Path, default=RESPONSE_DIR, help="directory of completed model runs")
    parser.add_argument("--progress-file", type=Path, help="write the current model and case to this file")
    args = parser.parse_args()
    examples = {row["example_id"]: row for row in map(
        json.loads, (ROOT / "examples.jsonl").read_text().splitlines()
    )}
    references = {row["example_id"]: row for row in map(
        json.loads, (ROOT / "references.jsonl").read_text().splitlines()
    )}
    summary = json.loads((args.reviews / "summary.json").read_text())
    if set(summary["model_order"]) != set(summary["runs"]):
        parser.error("the model run is incomplete")
    if summary["example_manifest_sha256"] != digest((ROOT / "examples.jsonl").read_bytes()):
        parser.error("the model run belongs to a different dataset")
    images = {
        profile: subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image], text=True, timeout=10
        ).strip()
        for profile, image in (("pilot-30", args.pilot_image), ("extension-60", args.image))
    }
    checks = []
    for model in summary["model_order"]:
        run_dir = args.reviews / Path(summary["runs"][model]["run_manifest"]).parent
        for example_id, example in examples.items():
            write_progress(args.progress_file, model, example_id)
            reference = references[example_id]
            profile = reference["test_profile"]
            row = json.loads((run_dir / (example_id + ".json")).read_text())
            validated = row["validation"]["status"] in {"valid", "fenced_json"}
            issues = row["structured_response"]["issues"] if validated else []
            patch = issues[0]["proposed_patch"] if issues else None
            if patch:
                result = verify(example, reference, args.repos / example["project"], patch, images[profile])
            else:
                result = {"status": "no_patch" if validated else "invalid_review",
                          "A": None, "T": None, "R": None}
            checks.append({"review_id": row["review_id"], "model": model, "example_id": example_id,
                           "test_profile": profile, **result})
    save(args.reviews / "patch-checks.json", {"test_image_ids": images, "checks": checks})


if __name__ == "__main__":
    main()
