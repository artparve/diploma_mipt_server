#!/usr/bin/python3
"""Receive a release via the existing forced SSH command."""

import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from time import sleep
from urllib.request import urlopen


ROOT = Path("/opt/mipt-site")
RELEASES = ROOT / "releases"
CURRENT = ROOT / "current"
LIMIT = 8 * 1024 * 1024
DASHBOARD = re.compile(r"monitoring/grafana/dashboards/(ccrqs(?:-[a-z0-9]+)*)[.]json")
MONITORING_DASHBOARDS = Path("/opt/ccrqs-monitoring/dashboards")
REQUIRED = {"release.txt", "backend/main.py", "backend/alembic.ini", "contracts/review_response_v4.schema.json", "frontend/dist/index.html"}
ALLOWED = re.compile(r"backend/(?:[\w.-]+/)*[\w.-]+\.(?:py|ini|txt)|frontend/dist/assets/[\w.-]+\.(?:js|css)")


def run(*command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def receive():
    raw = sys.stdin.buffer.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("Deployment archive too large")
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
        members = {}
        unpacked_size = 0
        # The sender lists files explicitly. Reject links, directories and path aliases.
        for entry in archive:
            path = PurePosixPath(entry.name)
            unpacked_size += entry.size
            if (not entry.isfile() or entry.name in members or path.as_posix() != entry.name or
                ".." in path.parts or unpacked_size > LIMIT or
                (entry.name not in REQUIRED and not DASHBOARD.fullmatch(entry.name) and not ALLOWED.fullmatch(entry.name))):
                raise ValueError("Invalid deployment archive")
            members[entry.name] = archive.extractfile(entry).read()
        if not REQUIRED.issubset(members):
            raise ValueError("Incomplete deployment archive")
    release = members["release.txt"].decode("ascii").strip()
    if not re.fullmatch("[a-f0-9]{40}", release):
        raise ValueError("Invalid release commit")
    for path, content in members.items():
        match = DASHBOARD.fullmatch(path)
        if match:
            dashboard = json.loads(content)
            if not isinstance(dashboard, dict) or dashboard.get("uid") != match[1]:
                raise ValueError(f"Invalid monitoring dashboard: {path}")
    return release, members


def switch(target):
    pending = ROOT / ".current-next"
    pending.unlink(missing_ok=True)
    pending.symlink_to(target)
    pending.replace(CURRENT)


def verify(release):
    for _ in range(25):
        try:
            with urlopen("http://127.0.0.1:8000/health", timeout=2) as response:
                if response.status == 200:
                    with urlopen("http://127.0.0.1:8000/", timeout=2) as page:
                        if f'content="{release}"'.encode() in page.read():
                            return
        except OSError:
            pass
        sleep(1)
    raise RuntimeError("Release verification failed on the host")


def deploy_monitoring(dashboards):
    for name, dashboard in dashboards.items():
        with tempfile.NamedTemporaryFile(dir=MONITORING_DASHBOARDS, delete=False) as output:
            pending = Path(output.name)
            try:
                output.write(dashboard)
                output.flush()
                pending.chmod(0o644)
                pending.replace(MONITORING_DASHBOARDS / name)
            finally:
                pending.unlink(missing_ok=True)
    run("/usr/bin/sudo", "-n", "/usr/bin/systemctl", "start", "ccrqs-monitoring.service")


def deploy():
    release, files = receive()
    RELEASES.mkdir(exist_ok=True)
    target = RELEASES / release
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=RELEASES) as temp:
            staging = Path(temp) / "release"
            staging.mkdir()
            for name, content in files.items():
                path = staging / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            shutil.move(staging, target)

    previous = CURRENT.resolve() if CURRENT.is_symlink() else None
    if previous is not None and previous != target:
        backups = ROOT / "backups"
        backups.mkdir(mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=backups, delete=False) as backup:
            try:
                run("/usr/bin/pg_dump", "--format=custom", "ccrqs", stdout=backup)
                Path(backup.name).replace(backups / f"before-{release}.dump")
            finally:
                Path(backup.name).unlink(missing_ok=True)
    env = {**os.environ, "CCRQS_DATABASE_URL": "postgresql:///ccrqs"}
    run("/usr/bin/python3", "-m", "alembic", "-c", "backend/alembic.ini", "upgrade", "head", cwd=target, env=env)
    switch(target)
    try:
        run("/usr/bin/sudo", "-n", "/usr/bin/systemctl", "restart", "mipt-site.service")
        verify(release)
    except (OSError, subprocess.SubprocessError, RuntimeError):
        if previous is not None:
            switch(previous)
        else:
            CURRENT.unlink(missing_ok=True)
        run("/usr/bin/sudo", "-n", "/usr/bin/systemctl", "restart", "mipt-site.service")
        raise
    dashboards = {PurePosixPath(path).name: content for path, content in files.items() if DASHBOARD.fullmatch(path)}
    if dashboards:
        deploy_monitoring(dashboards)
    print(f"Verified CCRQS {release}")


if __name__ == "__main__":
    deploy()
