"""Seqera and Synapse stand-ins: no test reaches either."""

import shutil
from pathlib import Path


class FakeSeqera:
    def __init__(self, files: dict[str, Path | None] | None = None, active=(), statuses=None,
                 workflow=None, tasks=None, log=None):
        self.files = dict(files or {})  # bucket key -> local file to serve, or None
        self.active = set(active)
        self.statuses = list(statuses or ["SUCCEEDED"])
        self.workflow_fields = workflow or {}
        self.task_list = tasks or []
        self.log_lines = log or []
        self.uploads: list[tuple[Path, str]] = []
        self.launch_files: list[str] = []
        self.relaunches: list[tuple] = []
        self.next_id = 0

    def browse(self, key: str) -> list[str]:
        key = key.strip("/") + "/"
        return sorted({k[len(key):].split("/")[0] for k in self.files if k.startswith(key)})

    def download(self, key: str, dest: Path) -> Path | None:
        source = self.files.get(key)
        if source is None:
            return None
        return Path(shutil.copy(source, dest / Path(key).name))

    def upload(self, local: Path, prefix: str) -> None:
        self.uploads.append((local, prefix))

    def _new_id(self) -> str:
        self.next_id += 1
        return f"run{self.next_id}"

    def run_launch_file(self, path: Path) -> str:
        self.launch_files.append(path.read_text())
        return self._new_id()

    def relaunch(self, run_id, name, profile, params_file, config, pre_run) -> str:
        self.relaunches.append((run_id, name, profile, Path(params_file).read_text()))
        return self._new_id()

    def workflow(self, run_id: str) -> dict:
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        return {"id": run_id, "status": status, **self.workflow_fields}

    def tasks(self, run_id: str) -> list[dict]:
        return self.task_list

    def log(self, run_id: str) -> list[str]:
        return self.log_lines

    def active_run_names(self) -> set[str]:
        return self.active


class FakeRecorder:
    def __init__(self):
        self.calls = []

    def launched(self, run_id, launch):
        self.calls.append(("launched", run_id, launch.run))

    def ended(self, run_id):
        self.calls.append(("ended", run_id))


def no_sleep(seconds: float) -> None:
    pass


# The bucket keys the fixture samplesheets name, all present.
ALIGN_INPUTS = {
    f"results/convert_ds1/fastq/{name}": None
    for name in ("SRR0001_1.fastq.gz", "SRR0001_2.fastq.gz", "SRR0002_1.fastq.gz", "SRR0002_2.fastq.gz",
                 "SRR0003_1.fastq.gz")
}
