"""Records a project's Seqera runs and their QC metrics in two tables in its Synapse project, and
writes its Results wiki page over them.

`runs` has one row per Seqera run: what ran, on which dataset and samples, its status, when Seqera
received and finished it, and where its outputs are. `launched` adds the row; `ended` sets the final
status and completion time from Seqera and, for a run that succeeded, loads its metrics.

`metrics` is long: one row per sample, metric and run, read by the readers its revision's catalog
entry names. Metrics with no value are left out. It holds each run's latest succeeded launch:
loading a launch's metrics replaces those of every launch of its run, so `ended` can be run again,
and a launch that a later succeeded launch of its run supersedes is not loaded. When a launch's
metrics cannot be read, what is recorded is kept.

Both tables are created on first use. Synapse credentials come from ~/.synapseConfig or
SYNAPSE_AUTH_TOKEN.
"""

import csv
import datetime as dt
import math
import numbers
import re
import string
import time
from pathlib import Path
from typing import Callable
from urllib.parse import quote

import pandas as pd
import synapseclient
from synapseclient import Column, Schema, Table, Wiki

from harness import metrics
from harness.config import Catalog, Project
from harness.launch import ENDED, Launch
from harness.metrics.rows import Row

HARNESS_REPOSITORY = "https://github.com/Sage-Bionetworks-Workflows/sage-seqera-harness"

RUNS_COLUMNS = [
    Column(name="seqera_run", columnType="STRING", maximumSize=20),
    Column(name="run_name", columnType="STRING", maximumSize=50),
    Column(name="dataset", columnType="STRING", maximumSize=50),
    Column(name="samples", columnType="STRING", maximumSize=1000),
    Column(name="pipeline", columnType="STRING", maximumSize=150),
    Column(name="revision", columnType="STRING", maximumSize=60),
    Column(name="status", columnType="STRING", maximumSize=20),
    Column(name="launched", columnType="DATE"),
    Column(name="ended", columnType="DATE"),
    Column(name="outdir", columnType="STRING", maximumSize=250),
    Column(name="seqera_url", columnType="LINK", maximumSize=200),
]
METRICS_COLUMNS = [
    Column(name="seqera_run", columnType="STRING", maximumSize=20),
    Column(name="run_name", columnType="STRING", maximumSize=50),
    Column(name="dataset", columnType="STRING", maximumSize=50),
    Column(name="sample", columnType="STRING", maximumSize=150),
    Column(name="source", columnType="STRING", maximumSize=100),
    Column(name="metric", columnType="STRING", maximumSize=150),
    Column(name="value", columnType="DOUBLE"),
    Column(name="text_value", columnType="STRING", maximumSize=100),
    Column(name="run_date", columnType="DATE"),
    Column(name="threshold", columnType="DOUBLE"),
    Column(name="passes", columnType="BOOLEAN"),
    Column(name="lab_value", columnType="DOUBLE"),
]
# A metrics row's key, and the fields `refresh --dry-run` compares.
ROW_KEY = ("seqera_run", "sample", "source", "metric")
ROW_FIELDS = ("value", "text_value", "threshold", "passes")


class SynapseError(Exception):
    pass


def login() -> synapseclient.Synapse:
    syn = synapseclient.Synapse(silent=True)
    syn.login(silent=True)
    return syn


def number(text: object) -> float | None:
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def utc_time(iso: str | None) -> pd.Timestamp:
    """A Seqera time as a naive UTC timestamp, which synapseclient stores as that instant; Synapse
    shows it in the viewer's time zone."""
    return pd.Timestamp(iso).tz_convert(None) if iso else pd.NaT


def samples_in(samplesheet: Path, column: str, template: str | None) -> str:
    """The samplesheet's samples in order, each under the name the pipeline gives its rows: the
    catalog's sample_name template where every column it names has a value, else the sample column."""
    fields = [name for _, name, _, _ in string.Formatter().parse(template or "") if name]
    with samplesheet.open(newline="") as f:
        names = []
        for row in csv.DictReader(f):
            if not row.get(column):
                continue
            if template and all(row.get(name) for name in fields):
                names.append(template.format_map(row))
            else:
                names.append(row[column])
    return ", ".join(dict.fromkeys(names))


def bucket_key(uri: str, bucket: str) -> str:
    prefix = f"s3://{bucket}/"
    if not uri.startswith(prefix):
        raise SynapseError(f"{uri} is not on {bucket}")
    return uri[len(prefix):].strip("/")


def records(run: pd.Series, rows: list[Row]) -> list[dict]:
    """The metrics table's rows for a run's metrics, less those with no value."""
    out = []
    for source, sample, metric, value in rows:
        num = number(value)
        if value is None or str(value).strip() == "" or (num is not None and math.isnan(num)):
            continue
        out.append({
            "seqera_run": run["seqera_run"],
            "run_name": run["run_name"],
            "dataset": run["dataset"],
            "sample": str(sample),
            "source": str(source)[:100],
            "metric": str(metric)[:150],
            "value": num,
            "text_value": None if num is not None else str(value)[:100],
            "run_date": run["launched"],
            "threshold": None,
            "passes": None,
            "lab_value": None,
        })
    return out


def _instant(value: object) -> pd.Timestamp:
    """A `launched` value as a timestamp: Synapse returns DATE columns as epoch milliseconds."""
    if isinstance(value, numbers.Real) and not isinstance(value, bool):  # numpy's scalars included
        return pd.Timestamp(value, unit="ms") if not math.isnan(value) else pd.NaT
    return pd.Timestamp(value) if value is not None else pd.NaT


def superseded_by(run: pd.Series, runs: pd.DataFrame) -> str | None:
    """The latest succeeded launch of the run's name launched after it, if any, from rows of the
    runs table."""
    launched = _instant(run["launched"])
    later = [(_instant(when), run_id) for run_id, name, status, when in
             zip(runs["seqera_run"], runs["run_name"], runs["status"], runs["launched"])
             if name == run["run_name"] and status == "SUCCEEDED" and run_id != run["seqera_run"]
             and _instant(when) > launched]
    return max(later)[1] if later else None


def _plain(value: object) -> object:
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return value


def _same(a: object, b: object) -> bool:
    a, b = _plain(a), _plain(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return math.isclose(a, b, rel_tol=1e-9)
    return a == b


def differences(old: list[dict], new: list[dict]) -> list[str]:
    """`+`, `-` and `~` lines for rows new, gone and changed, keyed as ROW_KEY."""
    def keyed(rows):
        return {tuple(str(r[k]) for k in ROW_KEY): r for r in rows}

    before, after = keyed(old), keyed(new)
    lines = []
    for key in sorted(before.keys() | after.keys()):
        label = " | ".join(key)
        if key not in before:
            lines.append(f"+ {label}: {_values(after[key])}")
        elif key not in after:
            lines.append(f"- {label}: {_values(before[key])}")
        elif not all(_same(before[key].get(f), after[key].get(f)) for f in ROW_FIELDS):
            lines.append(f"~ {label}: {_values(before[key])} -> {_values(after[key])}")
    return lines


def _values(row: dict) -> str:
    return ", ".join(f"{f}={_plain(row.get(f))}" for f in ROW_FIELDS if _plain(row.get(f)) is not None)


def wiki_table(sql: str) -> str:
    """A live table of a query, as the Synapse wiki embeds one."""
    # Spaces stay literal: the web client finds the table ID with /from\s+syn\d+/ before decoding.
    encoded = "".join(c if c.isalnum() or c == " " else quote(c, safe="") for c in sql)
    if not re.search(r"from\s+syn\d+", encoded, re.IGNORECASE):
        raise SynapseError(f"the web client would find no table in: {encoded}")
    return "${synapsetable?query=" + encoded + "&showquery=false&tableonly=true}"


def run_filter(patterns: list[str]) -> str:
    """A WHERE clause on run_name; `*` matches any characters."""
    terms = [f"run_name LIKE '{p.replace('*', '%')}'" if "*" in p else f"run_name = '{p}'" for p in patterns]
    return terms[0] if len(terms) == 1 else "(" + " OR ".join(terms) + ")"


def _day(value: object) -> str:
    when = _instant(value)
    return "" if pd.isna(when) else f"{when:%Y-%m-%d}"


def _pipeline_label(run) -> str:
    revision = run.revision[:7] if re.fullmatch(r"[0-9a-f]{40}", run.revision) else run.revision
    return f"{run.pipeline_name} {revision}"


def summary(project: Project, runs: pd.DataFrame, counts: pd.DataFrame, today: dt.date) -> str:
    """Which of the project's runs have worked, as of `today`: a sentence, then a row per run in
    runs.yml order. A run has worked when any launch of it succeeded, since its metrics are that
    launch's. `runs` is the runs table; `counts` has run_name, n_rows and n_samples per run."""
    names = list(project.runs)
    worked, not_yet, rows = 0, [], []
    for name in names:
        run = project.runs[name]
        launches = runs[runs["run_name"] == name].copy()
        launches["when"] = [_instant(v) for v in launches["launched"]]
        launches = launches.sort_values("when")
        succeeded = launches[launches["status"] == "SUCCEEDED"]
        if launches.empty:
            result, latest = "Not launched", ""
            not_yet.append(f"`{name}` (not launched)")
        else:
            last = launches.iloc[-1]
            latest = f"[{_day(last['launched'])}]({last['seqera_url']})"
            status = str(last["status"])
            if status == "SUCCEEDED":
                result = "**Succeeded**"
            elif not succeeded.empty:
                later = {"FAILED": "failed", "CANCELLED": "was cancelled"}.get(status, f"is {status.lower()}")
                result = f"**Succeeded** {_day(succeeded.iloc[-1]['launched'])}; a later launch {later}"
            elif status in ENDED:
                result = f"**{status.capitalize()}**"
            else:
                result = status.capitalize()
            if succeeded.empty:
                tries = f"{len(launches)} launch{'es' if len(launches) != 1 else ''}"
                not_yet.append(f"`{name}` ({status.lower()}, {tries})")
            else:
                worked += 1
        count = counts[counts["run_name"] == name]
        if count.empty:
            loaded = "none"
        else:
            n_rows, n_samples = int(count["n_rows"].iloc[0]), int(count["n_samples"].iloc[0])
            loaded = f"{n_rows} row{'s' * (n_rows != 1)}, {n_samples} sample{'s' * (n_samples != 1)}"
        rows.append(f"| `{name}` | {_pipeline_label(run)} | {run.dataset} | {result} | "
                    f"{len(launches)} | {latest} | {loaded} |")
    headline = f"As of {today:%Y-%m-%d}, **{worked} of {len(names)} runs have succeeded.**"
    if not_yet:
        headline += f" Not yet: {', '.join(not_yet)}."
    return "\n".join([
        "### Summary", "", headline, "",
        "| Run | Pipeline | Dataset | Result | Launches | Latest launch | Metrics loaded |",
        "|---|---|---|---|---|---|---|",
        *rows,
    ])


def results_page(project: Project, runs_id: str, metrics_id: str, opening: str = "") -> tuple[str, list[str]]:
    """The Results page's markdown, and the queries it embeds: the opening (the summary), the
    project's introduction, the tables, the Runs table, a section per `wiki.sections` entry, and each
    run's metrics across its samples."""
    queries = []

    def table(sql: str) -> str:
        queries.append(sql)
        return wiki_table(sql)

    md = f"{opening.strip()}\n\n" if opening else ""
    md += f"""{project.wiki.introduction.strip()}

{"The summary is as of the day this page was written. " if opening else ""}Every table below is a live query of two tables in this project: [runs](#!Synapse:{runs_id}), one row per Seqera run, and [metrics](#!Synapse:{metrics_id}), one row per run, sample and QC metric. Both are written by [sage-seqera-harness]({HARNESS_REPOSITORY}) as runs launch and finish.

### Runs

{table(f"SELECT run_name, dataset, samples, pipeline, revision, status, launched, ended, seqera_url FROM {runs_id} ORDER BY launched DESC, run_name")}
"""
    for section in project.wiki.sections:
        order = [c for c in ("dataset", "sample", "source", "metric") if c in section.columns]
        sql = f"SELECT {', '.join(section.columns)} FROM {metrics_id} WHERE {run_filter(section.runs)}"
        if order:
            sql += f" ORDER BY {', '.join(order)}"
        description = f"{section.description.strip()}\n\n" if section.description else ""
        md += f"""
### {section.title}

{description}{table(sql)}
"""
    md += f"""
### Each run's metrics across its samples

Mean, minimum and maximum of every numeric metric over the samples that report it.

{table(f"SELECT run_name, source, metric, COUNT(value) AS n_samples, AVG(value) AS mean_value, MIN(value) AS min_value, MAX(value) AS max_value FROM {metrics_id} WHERE value IS NOT NULL GROUP BY run_name, source, metric ORDER BY run_name, source, metric")}
"""
    return md, queries


class Synapse:
    """The project's tables and wiki. Also the recorder `harness.launch` calls as runs launch and end."""

    def __init__(self, project: Project, catalog: Catalog, seqera, syn: synapseclient.Synapse | None = None):
        self.project = project
        self.catalog = catalog
        self.seqera = seqera
        self.workspace = catalog.workspaces[project.workspace]
        self.syn = syn or login()
        self._tables: dict[str, str] = {}

    def table(self, name: str) -> str:
        if name not in self._tables:
            columns = RUNS_COLUMNS if name == "runs" else METRICS_COLUMNS
            table_id = self.syn.findEntityId(name, parent=self.project.synapse_project)
            if not table_id:
                schema = Schema(name=name, columns=columns, parent=self.project.synapse_project)
                table_id = self.syn.store(schema).id
            self._tables[name] = table_id
        return self._tables[name]

    def query(self, sql: str) -> pd.DataFrame:
        return self.syn.tableQuery(sql).asDataFrame()

    # Recording

    def launched(self, run_id: str, launch: Launch) -> None:
        runs_id = self.table("runs")
        if not self.query(f"SELECT seqera_run FROM {runs_id} WHERE seqera_run = '{run_id}'").empty:
            print(f"run {run_id} is already in the runs table")
            return
        run = self.project.runs[launch.run]
        pipeline = self.catalog.pipeline(run.pipeline_name)
        workflow = self.seqera.workflow(run_id)
        row = {
            "seqera_run": run_id,
            "run_name": launch.run,
            "dataset": run.dataset,
            "samples": samples_in(launch.samplesheet, pipeline.sample_column, pipeline.sample_name)
            if launch.samplesheet else "",
            "pipeline": launch.pipeline,
            "revision": launch.revision,
            "status": workflow["status"],
            "launched": utc_time(workflow.get("submit")),
            "ended": pd.NaT,
            "outdir": launch.outdir,
            "seqera_url": self.workspace.watch_url(run_id),
        }
        self.syn.store(Table(runs_id, pd.DataFrame([row])))
        print(f"recorded run {run_id} ({launch.run}) in the runs table")

    def update_run(self, workflow: dict) -> pd.Series:
        """Sets a run's status and times from Seqera; returns the run's row."""
        runs_id = self.table("runs")
        run_id = workflow["id"]
        result = self.syn.tableQuery(f"SELECT * FROM {runs_id} WHERE seqera_run = '{run_id}'")
        runs = result.asDataFrame()
        if runs.empty:
            raise SynapseError(f"run {run_id} is not in the runs table; record its launch first")
        runs["status"] = workflow["status"]
        runs["launched"] = utc_time(workflow.get("submit"))
        runs["ended"] = utc_time(workflow.get("complete")) if workflow["status"] in ENDED else pd.NaT
        self.syn.store(Table(runs_id, runs, etag=result.etag))
        return runs.iloc[0]

    def read_metrics(self, run: pd.Series) -> list[Row]:
        """The run's metrics, read by the entries of the revision it ran; raises NotLoaded when they
        cannot be read as those entries say."""
        project_run = self.project.runs.get(run["run_name"])
        if project_run is None:
            raise metrics.NotLoaded(f"{run['run_name']} is not a run in runs.yml")
        pipeline = self.catalog.pipeline(project_run.pipeline_name)
        revision = pipeline.revisions.get(run["revision"]) if pipeline else None
        if revision is None:
            raise metrics.NotLoaded(f"the catalog has no {project_run.pipeline_name} at {run['revision']}")
        base = bucket_key(run["outdir"], self.workspace.bucket)
        return metrics.collect(revision.metrics, self.seqera, base, run["seqera_run"])

    def record_end(self, workflow: dict) -> int:
        """Records an ended run's status and, if it succeeded, its metrics; how many were loaded."""
        run_id, status = workflow["id"], workflow["status"]
        metrics_id = self.table("metrics")
        run = self.update_run(workflow)
        print(f"run {run_id}: {status}")
        if status != "SUCCEEDED":
            return 0
        runs_id = self.table("runs")
        later = superseded_by(run, self.query(
            f"SELECT seqera_run, run_name, status, launched FROM {runs_id} WHERE run_name = '{run['run_name']}'"))
        if later:
            print(f"run {run_id}: not loading its metrics; {run['run_name']}'s later launch {later} succeeded")
            return 0
        try:
            rows = records(run, self.read_metrics(run))
        except metrics.NotLoaded as e:
            print(f"run {run_id}: no metrics loaded, and its recorded metrics are kept: {e}")
            return 0
        if not rows:
            print(f"run {run_id}: no metrics found under {run['outdir']}; its recorded metrics are kept")
            return 0
        old = self.syn.tableQuery(f"SELECT * FROM {metrics_id} WHERE run_name = '{run['run_name']}'")
        replaced = old.asDataFrame()
        if len(old.asRowSet().rows):
            self.syn.delete(old.asRowSet())
        self.syn.store(Table(metrics_id, pd.DataFrame(rows)))
        print(f"run {run_id}: {len(rows)} metrics loaded")
        earlier = sorted(set(replaced.get("seqera_run", pd.Series(dtype=str))) - {run_id})
        if earlier:
            print(f"run {run_id}: replaced the metrics of {run['run_name']}'s earlier launch "
                  f"{', '.join(earlier)}")
        return len(rows)

    def ended(self, run_id: str) -> int:
        return self.record_end(self.seqera.workflow(run_id))

    def _bring_up_to_date(self, runs: pd.DataFrame) -> int:
        """Records each run's current state from Seqera; how many have not ended."""
        still_open = 0
        for run_id, recorded in zip(runs["seqera_run"], runs["status"]):
            workflow = self.seqera.workflow(run_id)
            if workflow["status"] in ENDED:
                self.record_end(workflow)
            else:
                still_open += 1
                self.update_run(workflow)
                if workflow["status"] != recorded:
                    print(f"run {run_id}: {workflow['status']}")
        return still_open

    def sync(self, wait: bool = False, sleep: Callable[[float], None] = time.sleep) -> int:
        """Brings every run not ended up to date; with wait, every ten minutes until all have ended."""
        runs_id = self.table("runs")
        while True:
            still_open = self._bring_up_to_date(
                self.query(f"SELECT seqera_run, status FROM {runs_id} WHERE ended IS NULL"))
            print(f"{dt.datetime.now():%Y-%m-%d %H:%M} sync: {still_open} runs not ended", flush=True)
            if not wait or still_open == 0:
                return 0
            sleep(600)

    def refresh(self, dry_run: bool = False) -> int:
        """Brings every recorded run up to date, ended or not, so a change to a reader or a catalog
        entry reaches runs already recorded. With dry_run, prints how the metrics of each run's
        latest succeeded launch would differ from what is recorded for the run, and writes nothing."""
        runs_id = self.table("runs")
        if not dry_run:
            still_open = self._bring_up_to_date(self.query(f"SELECT seqera_run, status FROM {runs_id}"))
            print(f"refresh: {still_open} runs not ended")
            return 0
        metrics_id = self.table("metrics")
        recorded = self.query(f"SELECT run_name, {', '.join(ROW_KEY + ROW_FIELDS)} FROM {metrics_id}")
        changed = 0
        runs = self.query(f"SELECT * FROM {runs_id}")
        for _, run in runs.iterrows():
            if self.seqera.workflow(run["seqera_run"])["status"] != "SUCCEEDED" or superseded_by(run, runs):
                continue
            try:
                new = records(run, self.read_metrics(run))
            except metrics.NotLoaded as e:
                print(f"run {run['seqera_run']} ({run['run_name']}): would keep its recorded metrics: {e}")
                continue
            if not new:
                continue
            old = recorded[recorded["run_name"] == run["run_name"]].to_dict("records")
            for line in differences(old, new):
                print(line)
                changed += 1
        print(f"refresh --dry-run: {changed} row{'s' if changed != 1 else ''} differ")
        return 0

    # The Results page

    def wiki(self) -> str:
        runs_id, metrics_id = self.table("runs"), self.table("metrics")
        opening = summary(
            self.project,
            self.query(f"SELECT run_name, status, launched, seqera_url FROM {runs_id}"),
            self.query(f"SELECT run_name, COUNT(*) AS n_rows, COUNT(DISTINCT sample) AS n_samples "
                       f"FROM {metrics_id} GROUP BY run_name"),
            dt.datetime.now(dt.timezone.utc).date())
        md, queries = results_page(self.project, runs_id, metrics_id, opening)
        for sql in queries:
            self.syn.tableQuery(sql)
        owner = self.syn.get(self.project.synapse_project)
        headers = self.syn.getWikiHeaders(owner)
        home = next((h for h in headers if "parentId" not in h), None)
        if home is None:
            home_id = self.syn.store(Wiki(owner=owner, title=self.project.name, markdown="")).id
        else:
            home_id = home["id"]
            if home.get("title") != self.project.name:
                page = self.syn.getWiki(owner, subpageId=home_id)
                page.title = self.project.name
                self.syn.store(page)
        page = next((h for h in headers if h.get("title") == "Results"), None)
        if page is None:
            results = self.syn.store(Wiki(owner=owner, title="Results", markdown=md, parentWikiId=home_id))
        else:
            results = self.syn.getWiki(owner, subpageId=page["id"])
            results.markdown = md
            results = self.syn.store(results)
        url = f"https://www.synapse.org/Synapse:{self.project.synapse_project}/wiki/{results.id}"
        print(url)
        return url
