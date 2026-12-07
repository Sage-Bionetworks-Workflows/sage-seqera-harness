"""The catalog and project files, as pydantic models, and their loading and validation.

Every file is read with PyYAML's `safe_load`, which follows YAML 1.1 as Nextflow does, so `2.7e9`
is a string to the harness as it is to the pipeline. Loading collects every problem it finds and
raises them together, so one `check` reports them all.
"""

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


class ConfigError(Exception):
    """One or more problems in the catalog or project files."""

    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# The catalog


class Workspace(Model):
    organization: str
    name: str
    id: int
    web_url: str
    api_endpoint: str
    bucket: str
    compute_env: str
    credential: str
    shared: bool = False

    @field_validator("bucket")
    @classmethod
    def _bare_bucket(cls, value: str) -> str:
        if "://" in value or "/" in value:
            raise ValueError("a bucket name, without s3:// or a path")
        return value

    @property
    def ref(self) -> str:
        """The workspace as `tw` and SeqeraKit name it."""
        return f"{self.organization}/{self.name}"

    def uri(self, key: str) -> str:
        return f"s3://{self.bucket}/{key}"

    def watch_url(self, run_id: str) -> str:
        return f"{self.web_url.rstrip('/')}/orgs/{self.organization}/workspaces/{self.name}/watch/{run_id}"


class MetricsEntry(Model):
    reader: Literal["multiqc", "mqc_tsv", "wide_csv", "sra2fastq_manifest"]
    path: str
    source: str | None = None
    sample_column: str | None = None
    fastqc_renamed: bool = False

    @model_validator(mode="after")
    def _reader_options(self) -> "MetricsEntry":
        if self.reader in ("wide_csv", "sra2fastq_manifest") and not self.source:
            raise ValueError(f"a {self.reader} entry needs a source")
        if self.reader == "wide_csv" and not self.sample_column:
            raise ValueError("a wide_csv entry needs a sample_column")
        if self.reader != "wide_csv" and self.sample_column:
            raise ValueError("sample_column is for wide_csv entries")
        if self.reader != "multiqc" and self.fastqc_renamed:
            raise ValueError("fastqc_renamed is for multiqc entries")
        return self


class Revision(Model):
    nxf_ver: str | None = None
    env: dict[str, str] = {}
    config: str | None = None
    samplesheet_schema: str | None = None
    test: Literal["profile", "stub"] = "profile"
    presets: dict[str, dict[str, Any]] = {}
    metrics: list[MetricsEntry] = []


class Pipeline(Model):
    repository: str
    input_param: str = "input"
    outdir_param: str = "outdir"
    sample_column: str = "sample"
    sample_name: str | None = None
    revisions: dict[str, Revision] = Field(min_length=1)


class Catalog(Model):
    harness: str
    root: Path
    pipelines: dict[str, Pipeline] = {}
    workspaces: dict[str, Workspace] = {}

    def pipeline(self, name: str) -> Pipeline | None:
        return self.pipelines.get(pipeline_key(name))


def pipeline_key(name: str) -> str:
    """The catalog file a pipeline name refers to: `nf-core/rnaseq` is `pipelines/nf-core-rnaseq.yml`."""
    return name.replace("/", "-")


# A project


class Section(Model):
    title: str
    description: str | None = None
    runs: list[str] = Field(min_length=1)
    columns: list[str] = ["sample", "source", "metric", "value", "text_value", "run_date"]


class Wiki(Model):
    introduction: str
    sections: list[Section] = []


class Prefixes(Model):
    samplesheets: str
    outputs: str
    tests: str

    @field_validator("samplesheets", "outputs", "tests")
    @classmethod
    def _key(cls, value: str) -> str:
        return value.strip("/")


class CatalogPin(Model):
    repository: str
    ref: str


RUN_PIPELINE = re.compile(r"^(?P<pipeline>[^@\s]+)@(?P<revision>[^@\s]+)$")


class Run(Model):
    name: str = Field(pattern=r"^[a-z0-9_]+$")
    pipeline: str
    presets: list[str] = []
    dataset: str
    outdir: str
    config: list[str] = []
    after: list[str] = []

    @field_validator("pipeline")
    @classmethod
    def _pipeline_at_revision(cls, value: str) -> str:
        if not RUN_PIPELINE.match(value):
            raise ValueError("must be <pipeline>@<revision>")
        return value

    @field_validator("outdir")
    @classmethod
    def _outdir(cls, value: str) -> str:
        return value.strip("/")

    @field_validator("config")
    @classmethod
    def _under_conf(cls, value: list[str]) -> list[str]:
        for path in value:
            if not path.startswith("conf/"):
                raise ValueError(f"{path} is not under conf/")
        return value

    @property
    def pipeline_name(self) -> str:
        return RUN_PIPELINE.match(self.pipeline)["pipeline"]

    @property
    def revision(self) -> str:
        return RUN_PIPELINE.match(self.pipeline)["revision"]


class Project(Model):
    name: str = Field(pattern=r"^[a-z0-9-]+$")
    workspace: str
    synapse_project: str = Field(pattern=r"^syn\d+$")
    prefixes: Prefixes
    catalog: CatalogPin
    wiki: Wiki
    root: Path
    runs: dict[str, Run] = {}

    def params_file(self, run: str) -> Path:
        return self.root / "params" / f"{run}.yml"

    def samplesheet(self, run: str) -> Path:
        return self.root / "samplesheets" / f"{run}.csv"


# Loading


def read_yaml(path: Path) -> Any:
    with path.open() as f:
        return yaml.safe_load(f)


def _problems(source: str, error: ValidationError) -> list[str]:
    out = []
    for e in error.errors():
        where = ".".join(str(part) for part in e["loc"])
        out.append(f"{source}: {where + ': ' if where else ''}{e['msg']}")
    return out


def _load(path: Path, model: type[Model], problems: list[str], label: str | None = None, **extra) -> Any:
    label = label or str(path)
    try:
        data = read_yaml(path)
    except (OSError, yaml.YAMLError) as e:
        problems.append(f"{label}: {e}")
        return None
    if not isinstance(data, dict):
        problems.append(f"{label}: not a YAML mapping")
        return None
    try:
        return model.model_validate({**data, **extra})
    except ValidationError as e:
        problems.extend(_problems(label, e))
        return None


def load_catalog(root: Path) -> Catalog:
    """Every file in a catalog checkout; raises ConfigError with every problem found."""
    problems: list[str] = []
    meta = read_yaml(root / "catalog.yml") if (root / "catalog.yml").is_file() else None
    if not isinstance(meta, dict) or not meta.get("harness"):
        raise ConfigError([f"{root / 'catalog.yml'}: missing, or names no harness version"])
    pipelines = {}
    for path in sorted((root / "pipelines").glob("*.yml")):
        pipeline = _load(path, Pipeline, problems, f"pipelines/{path.name}")
        if pipeline:
            pipelines[path.stem] = pipeline
    workspaces = {}
    for path in sorted((root / "workspaces").glob("*.yml")):
        workspace = _load(path, Workspace, problems, f"workspaces/{path.name}")
        if workspace is None:
            continue
        if workspace.name != path.stem:
            problems.append(f"workspaces/{path.name}: name is {workspace.name}, not {path.stem}")
        workspaces[path.stem] = workspace
    if problems:
        raise ConfigError(problems)
    return Catalog(harness=str(meta["harness"]), root=root, pipelines=pipelines, workspaces=workspaces)


def load_project(root: Path) -> Project:
    """project.yml and runs.yml; raises ConfigError with every problem found."""
    problems: list[str] = []
    project = _load(root / "project.yml", Project, problems, "project.yml", root=root)
    runs: dict[str, Run] = {}
    try:
        data = read_yaml(root / "runs.yml") or {}
    except (OSError, yaml.YAMLError) as e:
        problems.append(f"runs.yml: {e}")
        data = {}
    if not isinstance(data, dict):
        problems.append("runs.yml: not a mapping of run names to runs")
        data = {}
    for name, body in data.items():
        if not isinstance(body, dict):
            problems.append(f"runs.yml: {name}: not a mapping")
            continue
        try:
            runs[str(name)] = Run.model_validate({**body, "name": str(name)})
        except ValidationError as e:
            problems.extend(_problems(f"runs.yml: {name}", e))
    if problems:
        raise ConfigError(problems)
    project.runs = runs
    return project


def resolve(project: Project, catalog: Catalog, runs: list[str] | None = None) -> list[str]:
    """Every problem with the project against the catalog: its workspace, and for each run named
    (every run, when none is), its pipeline, revision, presets, `after`, config files and params
    file."""
    problems = []
    if project.workspace not in catalog.workspaces:
        problems.append(f"project.yml: workspace {project.workspace} is not in the catalog")
    for name in runs or []:
        if name not in project.runs:
            problems.append(f"{name}: not a run in runs.yml")
    for name, run in project.runs.items():
        if runs and name not in runs:
            continue
        where = f"runs.yml: {name}"
        pipeline = catalog.pipeline(run.pipeline_name)
        if pipeline is None:
            problems.append(f"{where}: pipeline {run.pipeline_name} is not in the catalog")
        elif run.revision not in pipeline.revisions:
            problems.append(f"{where}: {run.pipeline_name} has no revision {run.revision} in the catalog")
        else:
            for preset in run.presets:
                if preset not in pipeline.revisions[run.revision].presets:
                    problems.append(f"{where}: {run.pipeline} offers no preset {preset}")
        for upstream in run.after:
            if upstream not in project.runs:
                problems.append(f"{where}: after names {upstream}, which is not a run")
        for path in run.config:
            if not (project.root / path).is_file():
                problems.append(f"{where}: config {path} does not exist")
        params = project.params_file(name)
        if params.is_file():
            try:
                data = read_yaml(params)
            except yaml.YAMLError as e:
                problems.append(f"params/{name}.yml: {e}")
            else:
                if data is not None and not isinstance(data, dict):
                    problems.append(f"params/{name}.yml: not a mapping of params")
    return problems


def run_params(project: Project, run: str) -> dict[str, Any]:
    """The run's own params file, or nothing if it has none."""
    path = project.params_file(run)
    return (read_yaml(path) or {}) if path.is_file() else {}
