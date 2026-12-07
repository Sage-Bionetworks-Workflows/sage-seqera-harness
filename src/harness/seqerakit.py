"""Renders a launch as a SeqeraKit launch file and the files it names, which `seqerakit launch.yml`
runs from their folder with no harness installed."""

import json
import shlex
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:
    from harness.launch import Launch

LAUNCH_FILE = "launch.yml"
PARAMS_FILE = "params.json"
CONFIG_FILE = "nextflow.config"
PRE_RUN_FILE = "pre-run.sh"


def launch_yaml(launch: "Launch") -> str:
    block = {
        "name": launch.name,
        "workspace": launch.workspace,
        "pipeline": launch.pipeline,
        "revision": launch.revision,
        "profile": launch.profile,
        "params-file": PARAMS_FILE,
        "config": CONFIG_FILE,
    }
    if launch.env:
        block["pre-run"] = PRE_RUN_FILE
    block["compute-env"] = launch.compute_env
    return yaml.safe_dump({"launch": [block]}, sort_keys=False)


def params_json(launch: "Launch") -> str:
    return json.dumps(launch.params, indent=2) + "\n"


def pre_run(launch: "Launch") -> str:
    return "".join(f"export {key}={shlex.quote(value)}\n" for key, value in launch.env.items())


def write(launch: "Launch", out: Path) -> list[Path]:
    """Writes the launch's files into out; the paths written, the launch file first."""
    out.mkdir(parents=True, exist_ok=True)
    files = {LAUNCH_FILE: launch_yaml(launch), PARAMS_FILE: params_json(launch), CONFIG_FILE: launch.config_text}
    if launch.env:
        files[PRE_RUN_FILE] = pre_run(launch)
    written = []
    for name, text in files.items():
        path = out / name
        path.write_text(text)
        written.append(path)
    return written
