"""Every call to Seqera Platform, in one workspace.

Anything that changes the workspace, and the bucket browsing and downloads that go through Data
Explorer, runs through SeqeraKit. Run status, the active-run listing, tasks and logs come from the
REST API: SeqeraKit starts a `tw` process per call, which is wasteful in a loop that polls every run
every minute, and `tw` does not return task scripts, which the FastQC renaming reads.
"""

import json
import os
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from seqerakit.seqeraplatform import (
    CommandError,
    ResourceExistsError,
    ResourceNotFoundError,
    SeqeraPlatform,
)

from harness.config import Workspace


class SeqeraError(Exception):
    pass


def _seqerakit() -> str:
    beside = Path(sys.executable).parent / "seqerakit"
    found = str(beside) if beside.exists() else shutil.which("seqerakit")
    if not found:
        raise SeqeraError("seqerakit is not installed")
    return found


class Seqera:
    def __init__(self, workspace: Workspace):
        if not os.environ.get("TOWER_ACCESS_TOKEN"):
            raise SeqeraError("TOWER_ACCESS_TOKEN is not set")
        self.workspace = workspace
        # tw, and so SeqeraKit, read these; the workspace file is their only source.
        os.environ["TOWER_API_ENDPOINT"] = workspace.api_endpoint
        os.environ["TOWER_WORKSPACE_ID"] = str(workspace.id)
        self.sp = SeqeraPlatform(json=True, print_stdout=False)
        self._credential: str | None = None

    # SeqeraKit

    def _tw(self, *args: str) -> dict | list | str:
        try:
            return getattr(self.sp, args[0])(*args[1:])
        except (CommandError, ResourceExistsError, ResourceNotFoundError) as e:
            raise SeqeraError(str(e)) from e

    def credential_id(self) -> str:
        """The AWS credential the workspace file names, which Data Explorer reads and writes with."""
        if self._credential is None:
            listing = self._tw("credentials", "list")
            for cred in listing.get("credentials", []) if isinstance(listing, dict) else []:
                if cred.get("provider") == "aws" and cred.get("name") == self.workspace.credential:
                    self._credential = cred["id"]
                    break
            else:
                raise SeqeraError(f"no AWS credential named {self.workspace.credential} in {self.workspace.ref}")
        return self._credential

    def _data_link(self, action: str, *args: str) -> dict | list | str:
        return self._tw("data_links", action, "--name", self.workspace.bucket, "-c", self.credential_id(), *args)

    def browse(self, key: str) -> list[str]:
        """The names in one folder of the bucket, folders without their trailing slash; none if the
        folder does not exist."""
        try:
            listing = self._data_link("browse", "--path", key.strip("/"))
        except SeqeraError:
            return []
        items = listing.get("items", []) if isinstance(listing, dict) else []
        return [item["name"].rstrip("/") for item in items]

    def download(self, key: str, dest: Path) -> Path | None:
        """Downloads one object into dest; its local path, or None if it is absent."""
        try:
            self._data_link("download", "-o", str(dest), key)
        except SeqeraError:
            return None
        path = dest / Path(key).name
        return path if path.exists() else None

    def upload(self, local: Path, prefix: str) -> None:
        self._data_link("upload", "-o", prefix.strip("/"), "--silent", str(local))

    def relaunch(self, run_id: str, name: str, profile: str, params_file: Path, config: Path,
                 pre_run: Path | None) -> str:
        args = ["runs", "relaunch", "-i", run_id, "--name", name, "--profile", profile,
                "--params-file", str(params_file), "--config", str(config)]
        if pre_run:
            args += ["--pre-run", str(pre_run)]
        out = self._tw(*args)
        run_id = out.get("workflowId") if isinstance(out, dict) else None
        if not run_id:
            raise SeqeraError(f"the relaunch returned no run ID: {out}")
        return run_id

    def run_launch_file(self, path: Path) -> str:
        """Runs `seqerakit --json` on a launch file, from its folder so the files it names resolve
        beside it; the launched run's ID."""
        result = subprocess.run(
            [_seqerakit(), "--json", path.name], cwd=path.parent, capture_output=True, text=True
        )
        for line in result.stdout.splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    out = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if out.get("workflowId"):
                    return out["workflowId"]
        raise SeqeraError(f"seqerakit launched nothing:\n{(result.stdout + result.stderr).strip()}")

    # REST reads

    def api(self, path: str, **query: str | int) -> dict:
        query = {**query, "workspaceId": self.workspace.id}
        url = f"{self.workspace.api_endpoint.rstrip('/')}{path}?{urllib.parse.urlencode(query)}"
        request = urllib.request.Request(
            url, headers={"Authorization": f"Bearer {os.environ['TOWER_ACCESS_TOKEN']}",
                          "Accept": "application/json"}
        )
        with urllib.request.urlopen(request) as response:
            return json.load(response)

    def workflow(self, run_id: str) -> dict:
        """The run as Seqera reports it: status, submit and complete times, revision and commit."""
        return self.api(f"/workflow/{run_id}")["workflow"]

    def tasks(self, run_id: str) -> list[dict]:
        """Every task of the run, a page of 100 at a time, the most the API returns at once."""
        tasks, offset = [], 0
        while True:
            page = self.api(f"/workflow/{run_id}/tasks", max=100, offset=offset)
            tasks += [entry.get("task", entry) for entry in page["tasks"]]
            offset += len(page["tasks"])
            if not page["tasks"] or offset >= page["total"]:
                return tasks

    def log(self, run_id: str) -> list[str]:
        """The head job's log, one entry per line."""
        return list(self.api(f"/workflow/{run_id}/log")["log"].get("entries") or [])

    def active_run_names(self) -> set[str]:
        """The names of the workspace's runs that are submitted or running."""
        names = set()
        for status in ("submitted", "running"):
            offset = 0
            while True:
                page = self.api("/workflow", max=100, offset=offset, attributes="minimal",
                                search=f"status:{status}")
                names |= {w["workflow"]["runName"] for w in page["workflows"]}
                offset += len(page["workflows"])
                if not page["workflows"] or not page.get("hasMore"):
                    break
        return names
