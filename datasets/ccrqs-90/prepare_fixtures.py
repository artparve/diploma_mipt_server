"""Recreate the Git objects that contain SWE-bench reference and test changes."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from run_reviews import ROOT


def fixture_commit(repo, base, example_id, source_patch, test_patch):
    with tempfile.TemporaryDirectory() as work:
        env = os.environ | {
            "GIT_INDEX_FILE": str(Path(work) / "index"),
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_AUTHOR_NAME": "CCRQS",
            "GIT_AUTHOR_EMAIL": "dataset@invalid.example",
            "GIT_COMMITTER_NAME": "CCRQS",
            "GIT_COMMITTER_EMAIL": "dataset@invalid.example",
            "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z",
            "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
        }

        def git(*args, data=None):
            return subprocess.check_output(
                ["git", "-C", str(repo), "-c", "commit.gpgSign=false", *args],
                input=data, stderr=subprocess.PIPE, env=env, timeout=30,
            ).decode().strip()

        git("read-tree", base)
        for patch in (source_patch, test_patch):
            git("apply", "--cached", "--whitespace=nowarn", "-", data=patch.encode())
        tree = git("write-tree")
        return git("commit-tree", tree, "-p", base, "-m", f"CCRQS reference fixture {example_id}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos", type=Path, required=True)
    args = parser.parse_args()
    examples = {entry["example_id"]: entry for entry in map(
        json.loads, (ROOT / "examples.jsonl").read_text().splitlines()
    )}
    for reference in map(json.loads, (ROOT / "references.jsonl").read_text().splitlines()):
        if reference.get("fixed_commit_kind") != "swebench_fixture":
            continue
        example = examples[reference["example_id"]]
        commit = fixture_commit(args.repos / example["project"], example["buggy_commit"],
                                reference["example_id"], reference["reference_diff"],
                                reference["test_fixture_patch"])
        if commit != reference["fixed_commit"]:
            raise ValueError(f"reference tree fingerprint changed for {reference['example_id']}")
        print(reference["example_id"], commit)


if __name__ == "__main__":
    main()
