"""Builds, checks, launches, watches, resumes and test-launches a project's runs.

Every launch path builds its launch with `build_launch`, so a dry run, `harness seqerakit`, a launch
and a test launch agree on the pipeline, params, config and pre-run variables.
"""

import csv
import json
import re
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any, Callable, Protocol

from harness import seqerakit
from harness.config import Catalog, Pipeline, Project, Revision, Workspace, pipeline_key, resolve, run_params
from harness.seqera import SeqeraError

PROFILE = "sage"
TEST_PROFILE = "test,sage"
ENDED = {"SUCCEEDED", "FAILED", "CANCELLED", "UNKNOWN"}
POLL_SECONDS = 60
HARNESS = "harness"


@dataclass
class Launch:
    """What one launch is, built from a catalog entry, a project and a run, never stored."""

    run: str
    name: str
    workspace: str
    pipeline: str
    revision: str
    profile: str
    params: dict[str, Any]
    sources: dict[str, str]
    config_text: str
    config_sources: list[str]
    env: dict[str, str]
    compute_env: str
    outdir: str
    samplesheet: Path | None = None
    samplesheet_prefix: str | None = None
    samplesheet_uri: str | None = None
    after: list[str] = field(default_factory=list)


class Recorder(Protocol):
    def launched(self, run_id: str, launch: Launch) -> None: ...
    def ended(self, run_id: str) -> None: ...


def retries_config() -> str:
    return (files("harness") / "retries.config").read_text()


def _with_newline(text: str) -> str:
    return text if text.endswith("\n") else text + "\n"


def entry(catalog: Catalog, pipeline_name: str, revision: str) -> tuple[Pipeline, Revision]:
    pipeline = catalog.pipeline(pipeline_name)
    return pipeline, pipeline.revisions[revision]


def workspace_of(project: Project, catalog: Catalog) -> Workspace:
    return catalog.workspaces[project.workspace]


def build_launch(project: Project, catalog: Catalog, run_name: str, test: bool = False) -> Launch:
    """The launch of a run: params resolved from its presets in order, then its params file, then
    the input and output params the harness supplies, each value with the file it came from; the
    harness's retries config, then the revision's config, then the run's own, each separated by a
    blank line; and the pre-run variables the revision sets. A test launch sets only the output
    param, under the project's test prefix."""
    run = project.runs[run_name]
    workspace = workspace_of(project, catalog)
    pipeline, revision = entry(catalog, run.pipeline_name, run.revision)
    catalog_file = f"pipelines/{pipeline_key(run.pipeline_name)}.yml"

    params: dict[str, Any] = {}
    sources: dict[str, str] = {}

    def put(values: dict[str, Any], source: str) -> None:
        for key, value in values.items():
            params[key] = value
            sources[key] = source

    samplesheet = project.samplesheet(run_name)
    samplesheet_prefix = samplesheet_uri = None
    if test:
        outdir = workspace.uri(f"{project.prefixes.tests}/{run_name}/")
        put({pipeline.outdir_param: outdir}, HARNESS)
    else:
        for preset in run.presets:
            put(revision.presets[preset], f"{catalog_file} ({run.revision} preset {preset})")
        put(run_params(project, run_name), f"params/{run_name}.yml")
        outdir = workspace.uri(f"{project.prefixes.outputs}/{run.outdir}/")
        if samplesheet.is_file():
            samplesheet_prefix = f"{project.prefixes.samplesheets}/{run_name}"
            samplesheet_uri = workspace.uri(f"{samplesheet_prefix}/{run_name}.csv")
            put({pipeline.input_param: samplesheet_uri}, HARNESS)
        put({pipeline.outdir_param: outdir}, HARNESS)

    parts = [retries_config()]
    config_sources = ["conf/retries.config (harness)"]
    if revision.config:
        parts.append(revision.config)
        config_sources.append(f"{catalog_file} ({run.revision} config)")
    for path in run.config:
        parts.append((project.root / path).read_text())
        config_sources.append(path)

    env = {}
    if revision.nxf_ver:
        env["NXF_VER"] = revision.nxf_ver
    env.update(revision.env)

    name = f"test_{run_name}" if test else run_name
    if workspace.shared:
        name = f"{project.name}_{name}"

    return Launch(
        run=run_name,
        name=name,
        workspace=workspace.ref,
        pipeline=pipeline.repository,
        revision=run.revision,
        profile=TEST_PROFILE if test else PROFILE,
        params=params,
        sources=sources,
        config_text="\n".join(_with_newline(p) for p in parts),
        config_sources=config_sources,
        env=env,
        compute_env=workspace.compute_env,
        outdir=outdir,
        samplesheet=samplesheet if samplesheet_prefix else None,
        samplesheet_prefix=samplesheet_prefix,
        samplesheet_uri=samplesheet_uri,
        after=list(run.after),
    )


# Checks


@dataclass
class CheckResult:
    problems: list[str] = field(default_factory=list)
    unchecked: list[str] = field(default_factory=list)


S3_URI = re.compile(r"s3://[^,\"\s]+")
# nf-schema's own keywords, left to the pipeline.
SCHEMA_SKIPPED = {"exists", "format", "meta", "errorMessage", "schema", "mimetype", "description",
                  "uniqueEntries", "uniqueItems", "dependentRequired", "help_text", "fa_icon"}


def read_samplesheet(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def missing_inputs(samplesheet: Path, workspace: Workspace, seqera) -> CheckResult:
    """Every path on the workspace bucket the samplesheet names must exist; paths on other buckets,
    which Data Explorer cannot browse, are listed as unchecked."""
    result = CheckResult()
    prefix = f"s3://{workspace.bucket}/"
    folders: dict[str, set[str]] = {}
    for uri in sorted(set(S3_URI.findall(samplesheet.read_text()))):
        if not uri.startswith(prefix):
            result.unchecked.append(uri)
            continue
        key = uri[len(prefix):].rstrip("/")
        folder, _, name = key.rpartition("/")
        if folder not in folders:
            folders[folder] = set(seqera.browse(folder))
        if name not in folders[folder]:
            result.problems.append(uri)
    return result


def raw_url(repository: str, revision: str, path: str) -> str:
    repository = repository.removesuffix(".git").rstrip("/")
    if repository.startswith("https://github.com/"):
        return f"https://raw.githubusercontent.com/{repository.removeprefix('https://github.com/')}/{revision}/{path}"
    return f"{repository}/raw/{revision}/{path}"


def fetch_json(url: str) -> dict:
    with urllib.request.urlopen(url) as response:
        return json.load(response)


def _as_type(text: str, types: str | list[str] | None) -> tuple[bool, Any]:
    if types is None:
        return True, text
    for kind in [types] if isinstance(types, str) else types:
        if kind == "string":
            return True, text
        if kind == "integer" and re.fullmatch(r"[+-]?\d+", text.strip()):
            return True, int(text)
        if kind == "number":
            try:
                return True, float(text)
            except ValueError:
                pass
        if kind == "boolean" and text.strip().lower() in ("true", "false"):
            return True, text.strip().lower() == "true"
    return False, None


def check_cell(text: str, schema: dict, inherited_type: Any = None) -> str | None:
    """Why a samplesheet cell fails its column's schema, read as the schema's type; None if it passes."""
    types = schema.get("type", inherited_type)
    ok, value = _as_type(text, types)
    if not ok:
        return f"{text!r} is not {' or '.join([types] if isinstance(types, str) else types)}"
    if "pattern" in schema and not re.search(schema["pattern"], text):
        return f"{text!r} does not match {schema['pattern']}"
    if "enum" in schema and value not in schema["enum"]:
        return f"{text!r} is not one of {schema['enum']}"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            return f"{value} is less than {schema['minimum']}"
        if "maximum" in schema and value > schema["maximum"]:
            return f"{value} is more than {schema['maximum']}"
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            return f"{text!r} is shorter than {schema['minLength']}"
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            return f"{text!r} is longer than {schema['maxLength']}"
    for branch in schema.get("allOf", []):
        if (error := check_cell(text, branch, types)) is not None:
            return error
    for keyword in ("anyOf", "oneOf"):
        if keyword in schema:
            errors = [check_cell(text, branch, types) for branch in schema[keyword]]
            if all(errors):
                return "; ".join(e for e in errors if e)
    return None


def check_samplesheet(rows: list[dict[str, str]], schema: dict) -> list[str]:
    """Each row against the items of an nf-schema samplesheet schema. An empty cell is an absent
    value, as nf-schema reads it."""
    items = schema.get("items", {})
    properties = items.get("properties", {})
    problems = []
    for line, row in enumerate(rows, start=2):
        for column in items.get("required", []):
            if not (row.get(column) or "").strip():
                problems.append(f"line {line}: {column} is required")
        for column, text in row.items():
            if column is None or not (text or "").strip() or column not in properties:
                continue
            column_schema = properties[column]
            error = check_cell(text, column_schema)
            if error:
                message = column_schema.get("errorMessage")
                problems.append(f"line {line}: {column}: {message or error}")
    return problems


def check(project: Project, catalog: Catalog, runs: list[str], seqera=None,
          fetch: Callable[[str], dict] | None = None) -> CheckResult:
    """Offline, the files against the catalog; with seqera as well, each samplesheet's paths on the
    workspace bucket and each samplesheet against its pipeline's schema, where the catalog names one."""
    result = CheckResult(problems=resolve(project, catalog, runs))
    if seqera is None or result.problems:
        return result
    workspace = workspace_of(project, catalog)
    for run_name in runs:
        run = project.runs[run_name]
        samplesheet = project.samplesheet(run_name)
        if not samplesheet.is_file():
            continue
        found = missing_inputs(samplesheet, workspace, seqera)
        result.problems += [f"samplesheets/{run_name}.csv: {uri} is not on the bucket" for uri in found.problems]
        result.unchecked += [f"samplesheets/{run_name}.csv: {uri}" for uri in found.unchecked]
        pipeline, revision = entry(catalog, run.pipeline_name, run.revision)
        if revision.samplesheet_schema:
            url = raw_url(pipeline.repository, run.revision, revision.samplesheet_schema)
            try:
                schema = (fetch or fetch_json)(url)
            except (urllib.error.URLError, json.JSONDecodeError) as e:
                result.problems.append(f"samplesheets/{run_name}.csv: cannot read the schema at {url}: {e}")
                continue
            result.problems += [f"samplesheets/{run_name}.csv: {p}"
                                for p in check_samplesheet(read_samplesheet(samplesheet), schema)]
    return result


def report(result: CheckResult, ok: bool = True) -> int:
    """Prints a check's result as `check` does, with `ok` when there is no problem and ok is
    set; its exit status."""
    for uri in result.unchecked:
        print(f"unchecked (not on the workspace bucket): {uri}")
    for problem in result.problems:
        print(problem)
    if result.problems:
        print(f"{len(result.problems)} problem{'s' if len(result.problems) != 1 else ''}")
        return 1
    if ok:
        print("ok")
    return 0


# Printing a launch


def describe(launch: Launch, heading: str) -> None:
    """A dry run: the launch file, then the resolved params with their sources, the config's parts
    and the pre-run script."""
    print(f"== {launch.run} ({heading})")
    if launch.samplesheet:
        print(f"upload samplesheets/{launch.run}.csv to {launch.samplesheet_uri}")
    if launch.after:
        print(f"after: {', '.join(launch.after)}")
    print(f"-- {seqerakit.LAUNCH_FILE}")
    print(seqerakit.launch_yaml(launch), end="")
    print(f"-- {seqerakit.PARAMS_FILE}, each value with the file it came from")
    width = max((len(k) for k in launch.params), default=0)
    for key, value in launch.params.items():
        print(f"  {key + ':':<{width + 1}} {json.dumps(value)}    # {launch.sources[key]}")
    print(f"-- {seqerakit.CONFIG_FILE}: {', then '.join(launch.config_sources)}")
    if launch.env:
        print(f"-- {seqerakit.PRE_RUN_FILE}")
        print(seqerakit.pre_run(launch), end="")


# Watching


LOG_ERROR = re.compile(r"ERROR ~|^Error |does not match workflow required version")


def last_log(seqera, run_id: str, sleep: Callable[[float], None] = time.sleep) -> list[str]:
    """The head job's error, or the log's last lines if none appears. Seqera marks a run ended
    before the head job's last lines reach its log, so this waits up to five minutes for it."""
    lines: list[str] = []
    for tries in range(10):
        lines = [line for line in seqera.log(run_id) if line.strip() and "Next page:" not in line]
        if any(LOG_ERROR.search(line) for line in lines):
            break
        if tries < 9:
            sleep(30)
    start = next((i for i, line in enumerate(lines) if LOG_ERROR.search(line)), None)
    if start is None:
        return lines[-15:]
    out = []
    for line in lines[start:]:
        if line.startswith("Command executed"):
            break
        out.append(line)
    return out[:25]


def _task_line(task: dict) -> str:
    tag = f" ({task['tag']})" if task.get("tag") else ""
    exit_status = f", exit {task['exitStatus']}" if task.get("exitStatus") is not None else ""
    return f"  {task.get('process')}{tag}: {task.get('status')}{exit_status}"


def watch(seqera, runs: dict[str, str], recorder: Recorder | None = None,
          sleep: Callable[[float], None] = time.sleep) -> bool:
    """Polls each run (ID → run name) once a minute until every one has ended, printing status
    changes, new failed tasks, and for a run that did not succeed, the head job's error. Records
    each ended run. True if every run succeeded."""
    status: dict[str, str | None] = dict.fromkeys(runs)
    seen: dict[str, set] = {run_id: set() for run_id in runs}
    waiting = list(runs)
    succeeded = True
    while waiting:
        for run_id in list(waiting):
            try:
                now = seqera.workflow(run_id)["status"]
                failed = [t for t in seqera.tasks(run_id) if t.get("status") in ("FAILED", "ABORTED")]
            except (urllib.error.URLError, OSError, KeyError) as e:
                print(f"run {run_id}: cannot read its state from Seqera: {e}")
                continue
            if now != status[run_id]:
                print(f"run {run_id} ({runs[run_id]}): {now}", flush=True)
                status[run_id] = now
            new = [t for t in failed if (t.get("taskId"), t.get("status")) not in seen[run_id]]
            if new:
                print(f"run {run_id} ({runs[run_id]}) failed tasks:")
                for task in sorted(new, key=_task_line):
                    print(_task_line(task))
                    seen[run_id].add((task.get("taskId"), task.get("status")))
            if now in ENDED:
                waiting.remove(run_id)
                if now != "SUCCEEDED":
                    succeeded = False
                    print(f"run {run_id} last log lines:")
                    for line in last_log(seqera, run_id, sleep):
                        print(f"  {line}")
                if recorder:
                    record(recorder.ended, run_id)
        if waiting:
            sleep(POLL_SECONDS)
    return succeeded


def record(method: Callable, *args) -> None:
    """Records in Synapse; a failure is reported and stops nothing."""
    try:
        method(*args)
    except Exception as e:  # noqa: BLE001 -- recording never stops a launch
        print(f"recording in Synapse failed: {type(e).__name__}: {e}")


# Launching


def _refuse_active(launches: list[Launch], seqera) -> list[str]:
    active = seqera.active_run_names()
    return [f"{launch.run}: a run named {launch.name} is already submitted or running"
            for launch in launches if launch.name in active]


def _upload(launch: Launch, seqera) -> None:
    if launch.samplesheet:
        seqera.upload(launch.samplesheet, launch.samplesheet_prefix)


def launch(project: Project, catalog: Catalog, runs: list[str], seqera, recorder: Recorder | None = None,
           after: str | None = None, dry_run: bool = False,
           sleep: Callable[[float], None] = time.sleep) -> int:
    """What launch.sh does: checks every run, waits for --after, refuses a run whose name is active,
    uploads each samplesheet, launches each run from its SeqeraKit file, records it, and watches
    every launch to its end. Its exit status."""
    offline = check(project, catalog, runs)
    if offline.problems:
        return report(offline)
    workspace = workspace_of(project, catalog)
    launches = [build_launch(project, catalog, run) for run in runs]

    if after and not dry_run:
        print(f"waiting for run {after} to succeed")
        if not watch(seqera, {after: after}, sleep=sleep):
            print(f"run {after} did not succeed; nothing launched")
            return 1

    online = check(project, catalog, runs, seqera)
    online.problems += _refuse_active(launches, seqera)
    if report(online, ok=False):
        return 1

    if dry_run:
        for item in launches:
            describe(item, "dry run" + (f", after run {after}" if after else ""))
        return 0

    launched: dict[str, str] = {}
    status = 0
    for item in launches:
        try:
            _upload(item, seqera)
            with tempfile.TemporaryDirectory() as tmp:
                seqerakit.write(item, Path(tmp))
                run_id = seqera.run_launch_file(Path(tmp) / seqerakit.LAUNCH_FILE)
        except SeqeraError as e:
            print(f"{item.run}: launch failed: {e}")
            status = 1
            break
        print(f"launched {item.run}: {run_id}  {workspace.watch_url(run_id)}", flush=True)
        if recorder:
            record(recorder.launched, run_id, item)
        launched[run_id] = item.run
    if launched and not watch(seqera, launched, recorder, sleep):
        status = 1
    print("all runs ended" if launched else "nothing launched")
    return status


def resume(project: Project, catalog: Catalog, run_id: str, run: str, seqera, recorder: Recorder | None = None,
           dry_run: bool = False, sleep: Callable[[float], None] = time.sleep) -> int:
    """What `launch.sh --resume` does: relaunches an ended run of RUN with RUN's current params,
    config and pre-run variables, reusing its cached tasks. Refused when RUN's pinned revision is not
    the one the ended run ran, since a relaunch runs the commit it ran."""
    offline = check(project, catalog, [run])
    if offline.problems:
        return report(offline)
    workspace = workspace_of(project, catalog)
    item = build_launch(project, catalog, run)
    ran = seqera.workflow(run_id)
    if item.revision not in (ran.get("revision"), ran.get("commitId")):
        print(f"{run}: run {run_id} ran revision {ran.get('revision')} (commit {ran.get('commitId')}), "
              f"and {run} pins {item.revision}; a relaunch runs the commit the run ran, so launch {run} anew")
        return 1

    online = check(project, catalog, [run], seqera)
    online.problems += _refuse_active([item], seqera)
    if report(online, ok=False):
        return 1

    if dry_run:
        describe(item, f"dry run, resuming {run_id}")
        return 0

    try:
        _upload(item, seqera)
        with tempfile.TemporaryDirectory() as tmp:
            written = {p.name: p for p in seqerakit.write(item, Path(tmp))}
            new_id = seqera.relaunch(
                run_id, item.name, item.profile, written[seqerakit.PARAMS_FILE],
                written[seqerakit.CONFIG_FILE], written.get(seqerakit.PRE_RUN_FILE),
            )
    except SeqeraError as e:
        print(f"{run}: relaunch failed: {e}")
        return 1
    print(f"launched {run}: {new_id}  {workspace.watch_url(new_id)} (resuming {run_id})", flush=True)
    if recorder:
        record(recorder.launched, new_id, item)
    ok = watch(seqera, {new_id: run}, recorder, sleep)
    print("all runs ended")
    return 0 if ok else 1


def test(project: Project, catalog: Catalog, run: str, seqera, dry_run: bool = False,
         sleep: Callable[[float], None] = time.sleep) -> int:
    """Launches the run's pipeline, revision, config and variables on its test profile, with only
    the output param set, under the project's test prefix, recording nothing in Synapse."""
    offline = check(project, catalog, [run])
    if offline.problems:
        return report(offline)
    r = project.runs[run]
    _, revision = entry(catalog, r.pipeline_name, r.revision)
    if revision.test == "stub":
        print(f"{run}: {r.pipeline} is tested with a stub run, which the harness does not launch yet")
        return 1
    item = build_launch(project, catalog, run, test=True)
    if dry_run:
        describe(item, "test, dry run")
        return 0
    try:
        with tempfile.TemporaryDirectory() as tmp:
            seqerakit.write(item, Path(tmp))
            run_id = seqera.run_launch_file(Path(tmp) / seqerakit.LAUNCH_FILE)
    except SeqeraError as e:
        print(f"{run}: test launch failed: {e}")
        return 1
    print(f"launched {item.name}: {run_id}  {workspace_of(project, catalog).watch_url(run_id)}", flush=True)
    ok = watch(seqera, {run_id: item.name}, sleep=sleep)
    print("all runs ended")
    return 0 if ok else 1
