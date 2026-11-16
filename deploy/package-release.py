#!/usr/bin/env python3
"""Build the release archive consumed by mipt-deploy.py."""

import io
import json
from pathlib import Path
import re
import sys
import tarfile


root = Path(__file__).resolve().parents[1]
release, output = sys.argv[1:]
if not re.fullmatch("[a-f0-9]{40}", release):
    raise SystemExit("Expected the full commit SHA")


def add_content(archive, name, data):
    member = tarfile.TarInfo(name)
    member.size = len(data)
    archive.addfile(member, io.BytesIO(data))


index = root / "frontend/dist/index.html"
with tarfile.open(output, "w:gz") as archive:
    add_content(archive, "release.txt", (release + "\n").encode("ascii"))
    marker = f'<meta name="ccrqs-release" content="{release}">'
    add_content(archive, "frontend/dist/index.html", index.read_text(encoding="utf-8").replace("</head>", marker + "\n  </head>").encode("utf-8"))
    for path in sorted((root / "backend").rglob("*")):
        if path.is_file() and path.suffix in {".py", ".ini", ".txt"}:
            archive.add(path, path.relative_to(root).as_posix())
    for path in sorted((root / "frontend/dist/assets").iterdir()):
        archive.add(path, path.relative_to(root).as_posix())
    contract = "contracts/review_response_v4.schema.json"
    archive.add(root / contract, contract)
    for dashboard in sorted((root / "monitoring/grafana/dashboards").glob("*.json")):
        definition = json.loads(dashboard.read_bytes())
        panel_ids = [panel["id"] for panel in definition["panels"]]
        if definition["uid"] != dashboard.stem or len(set(panel_ids)) != len(panel_ids):
            raise SystemExit(f"Invalid dashboard UID or duplicate panel IDs: {dashboard.name}")
        archive.add(dashboard, dashboard.relative_to(root).as_posix())
