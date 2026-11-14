"""Exercise the running API and PostgreSQL using a synthetic pipeline import batch."""

import argparse
import copy
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


def request_json(base_url, path, payload=None, token=None):
    headers = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(base_url + path, data=data, headers=headers)
    try:
        with urlopen(request, timeout=15) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


def check_import(base_url, token, batch):
    items = batch["items"]
    assert items and all(item["run"]["synthetic"] is True for item in items)
    assert request_json(base_url, "/health") == (200, {"status": "ok"})
    assert request_json(base_url, "/api/v1/import", batch)[0] == 401

    def post(items):
        status, result = request_json(base_url, "/api/v1/import", {**batch, "items": items}, token)
        assert status == 200, (status, result)
        return result

    first = post(items)
    assert len(first) == len(items)
    assert all(row["status"] in ("accepted", "already_accepted") for row in first), first
    assert all(row["publication_status"] == "pending_review" for row in first), first
    repeated = post(items)
    assert all(row["status"] == "already_accepted" for row in repeated), repeated
    assert [row["review_id"] for row in first] == [row["review_id"] for row in repeated]

    changed_review, changed_example, changed_run = (copy.deepcopy(items[0]) for _ in range(3))
    changed_review["review"]["prompt"] += "\nConflicting data."
    changed_example["example"]["allowed_context"] += "\nConflicting data."
    changed_run["run"]["backend"] += "-conflict"
    invalid = copy.deepcopy(items[0])
    invalid["example"]["source_files"][0]["sha256"] = "0" * 64
    bad_schema = copy.deepcopy(next(item for item in items if item["review"]["structured_response"] is not None))
    bad_schema["review"]["structured_response"]["schema_version"] = "unknown"
    fresh = copy.deepcopy(items[0])
    fresh["review"]["external_id"] += f":smoke:{uuid4().hex}"
    mixed = post([changed_review, changed_example, changed_run, invalid, bad_schema, [], fresh])
    assert [row.get("error_code", row["status"]) for row in mixed] == [
        "result_conflict", "example_conflict", "run_conflict", "invalid_item", "invalid_item", "invalid_item", "accepted",
    ], mixed

    fresh["review"]["external_id"] += ":parallel"
    with ThreadPoolExecutor(max_workers=4) as executor:
        concurrent = [result[0] for result in executor.map(post, [[fresh]] * 4)]
    assert sum(row["status"] == "accepted" for row in concurrent) == 1, concurrent
    assert sum(row["status"] == "already_accepted" for row in concurrent) == 3, concurrent
    assert len({row["review_id"] for row in concurrent}) == 1, concurrent
    print(f"PASS: {len(items)} synthetic reviews, repeat, mixed batch, validation, conflicts and concurrent import")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    args = parser.parse_args()
    token = os.environ.get("CCRQS_IMPORT_TOKEN", "local-ccrqs-import")
    check_import(args.base_url.rstrip("/"), token, json.loads(args.batch.read_bytes()))


if __name__ == "__main__":
    main()
