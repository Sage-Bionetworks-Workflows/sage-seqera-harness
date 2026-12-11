import datetime as dt
from types import SimpleNamespace

import pandas as pd

from conftest import FIXTURES
from fakes import FakeSeqera
from harness import synapse
from harness.synapse import Synapse, differences, results_page, run_filter, samples_in

M = FIXTURES / "metrics"


class FakeResult:
    def __init__(self, df):
        self.df, self.etag = df, "etag"

    def asDataFrame(self):
        return self.df.copy()

    def asRowSet(self):
        return SimpleNamespace(rows=list(range(len(self.df))))


class FakeSyn:
    def __init__(self, runs: pd.DataFrame, metrics: pd.DataFrame | None = None):
        self.runs, self.metrics = runs, metrics if metrics is not None else pd.DataFrame()
        self.stored, self.deleted = [], []

    def findEntityId(self, name, parent):
        return {"runs": "syn1", "metrics": "syn2"}[name]

    def tableQuery(self, sql):
        return FakeResult(self.runs if "FROM syn1" in sql else self.metrics)

    def store(self, obj):
        self.stored.append(obj)
        return obj

    def delete(self, rows):
        self.deleted.append(rows)


def run_row(**fields):
    row = {"seqera_run": "run1", "run_name": "align", "dataset": "DS1", "revision": "1.0.0", "status": "RUNNING",
           "launched": pd.Timestamp("2026-12-01"), "ended": pd.NaT, "outdir": "s3://demo-lab-bucket/results/align_v1/"}
    return pd.DataFrame([{**row, **fields}])


def test_samples_follow_the_catalog_template(project):
    sheet = project.samplesheet("align")
    assert samples_in(sheet, "sample", "{sample}_REP{replicate}") == "A_REP1, A_REP2, B_REP1"
    assert samples_in(sheet, "sample", None) == "A, B"


def test_run_filter():
    assert run_filter(["align"]) == "run_name = 'align'"
    assert run_filter(["convert*", "x"]) == "(run_name LIKE 'convert%' OR run_name = 'x')"


def test_results_page(project):
    md, queries = results_page(project, "syn1", "syn2")
    assert md.startswith("A made-up project for the harness's tests.\n\nEvery table below")
    assert [line for line in md.splitlines() if line.startswith("### ")] == [
        "### Runs", "### Conversions", "### Alignment", "### Each run's metrics across its samples"]
    assert "Read lengths from the conversion runs." in md
    assert queries[1] == ("SELECT dataset, sample, metric, value FROM syn2 WHERE run_name LIKE 'convert%' "
                          "ORDER BY dataset, sample, metric")
    assert queries[2] == ("SELECT sample, source, metric, value, text_value, run_date FROM syn2 "
                          "WHERE run_name = 'align' ORDER BY sample, source, metric")


def test_differences():
    key = {"seqera_run": "r", "sample": "A", "source": "s"}
    old = [{**key, "metric": "m1", "value": 1.0, "text_value": None, "threshold": float("nan"), "passes": None},
           {**key, "metric": "m2", "value": 2.0, "text_value": None, "threshold": None, "passes": None}]
    new = [{**key, "metric": "m1", "value": 1.0, "text_value": None, "threshold": None, "passes": None},
           {**key, "metric": "m2", "value": 3.0, "text_value": None, "threshold": None, "passes": None},
           {**key, "metric": "m3", "value": None, "text_value": "OK", "threshold": None, "passes": None}]
    assert differences(old, new) == ["~ r | A | s | m2: value=2.0 -> value=3.0", "+ r | A | s | m3: text_value=OK"]
    assert differences(new[:1], []) == ["- r | A | s | m1: value=1.0"]


def test_unreadable_metrics_keep_what_is_recorded(project, catalog, capsys):
    files = {"results/align_v1/multiqc/a/multiqc_data/multiqc_data.json": M / "multiqc_old.json",
             "results/align_v1/multiqc/b/multiqc_data/multiqc_data.json": M / "multiqc_old.json"}
    syn = FakeSyn(run_row())
    recorder = Synapse(project, catalog, FakeSeqera(files=files), syn=syn)
    assert recorder.record_end({"id": "run1", "status": "SUCCEEDED"}) == 0
    assert "matched 2 files" in capsys.readouterr().out
    assert len(syn.stored) == 1 and syn.deleted == []  # the runs row only


def test_metrics_replace_what_is_recorded(project, catalog, capsys):
    files = {"results/align_v1/multiqc/a/multiqc_data/multiqc_data.json": M / "multiqc_new.json",
             "results/align_v1/counts/A/summary.csv": M / "summary.csv"}
    syn = FakeSyn(run_row(), metrics=pd.DataFrame([{"seqera_run": "run1"}]))
    recorder = Synapse(project, catalog, FakeSeqera(files=files), syn=syn)
    assert recorder.record_end({"id": "run1", "status": "SUCCEEDED", "complete": "2026-12-02T00:00:00Z"}) == 4
    assert len(syn.deleted) == 1
    stored = syn.stored[-1].asDataFrame()
    assert set(stored["source"]) == {"FastQC", "samtools", "Widget summary"}
    assert "run run1: 4 metrics loaded" in capsys.readouterr().out


ALIGN_FILES = {"results/align_v1/multiqc/a/multiqc_data/multiqc_data.json": M / "multiqc_new.json",
               "results/align_v1/counts/A/summary.csv": M / "summary.csv"}


def two_launches(earlier_status="SUCCEEDED", later_status="SUCCEEDED") -> pd.DataFrame:
    """Two launches of `align`, launched times as Synapse returns them: epoch milliseconds."""
    return pd.concat([
        run_row(seqera_run="run0", status=earlier_status, launched=pd.Timestamp("2026-11-01").value // 10**6),
        run_row(seqera_run="run1", status=later_status, launched=pd.Timestamp("2026-12-01").value // 10**6),
    ], ignore_index=True)


def test_superseded_by():
    runs = two_launches()
    assert synapse.superseded_by(runs.iloc[0], runs) == "run1"
    assert synapse.superseded_by(runs.iloc[1], runs) is None
    assert synapse.superseded_by(run_row(seqera_run="run0", launched=pd.Timestamp("2026-11-01")).iloc[0], runs) == "run1"
    failed_later = two_launches(later_status="FAILED")
    assert synapse.superseded_by(failed_later.iloc[0], failed_later) is None
    other = two_launches()
    other.loc[1, "run_name"] = "convert_ds1"
    assert synapse.superseded_by(other.iloc[0], other) is None


def test_a_superseded_launch_loads_no_metrics(project, catalog, capsys):
    syn = FakeSyn(two_launches(), metrics=pd.DataFrame([{"seqera_run": "run1", "run_name": "align"}]))
    recorder = Synapse(project, catalog, FakeSeqera(files=ALIGN_FILES, workflow={"submit": "2026-11-01T00:00:00Z"}),
                       syn=syn)
    assert recorder.record_end({"id": "run0", "status": "SUCCEEDED", "submit": "2026-11-01T00:00:00Z"}) == 0
    assert len(syn.stored) == 1 and syn.deleted == []  # the runs row only
    assert "align's later launch run1 succeeded" in capsys.readouterr().out


def test_loading_replaces_an_earlier_launchs_metrics(project, catalog, capsys):
    syn = FakeSyn(two_launches(), metrics=pd.DataFrame([{"seqera_run": "run0", "run_name": "align"}]))
    recorder = Synapse(project, catalog, FakeSeqera(files=ALIGN_FILES), syn=syn)
    assert recorder.record_end({"id": "run1", "status": "SUCCEEDED", "submit": "2026-12-01T00:00:00Z"}) == 4
    assert len(syn.deleted) == 1
    assert "replaced the metrics of align's earlier launch run0" in capsys.readouterr().out


def test_refresh_dry_run_compares_the_latest_launch_with_its_runs_rows(project, catalog, capsys):
    old = {"seqera_run": "run0", "run_name": "align", "sample": "A", "source": "FastQC", "metric": "old_metric",
           "value": 1.0, "text_value": None, "threshold": None, "passes": None}
    syn = FakeSyn(two_launches(), metrics=pd.DataFrame([old]))
    Synapse(project, catalog, FakeSeqera(files=ALIGN_FILES), syn=syn).refresh(dry_run=True)
    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line.startswith("-")] == ["- run0 | A | FastQC | old_metric: value=1.0"]
    assert {line.split(" | ")[0] for line in lines if line.startswith("+")} == {"+ run1"}


def launch_row(run_id, name, status, day):
    return {"seqera_run": run_id, "run_name": name, "status": status,
            "launched": pd.Timestamp(day).value // 10**6, "seqera_url": f"https://seqera/{run_id}"}


def test_summary_says_which_runs_worked(project):
    runs = pd.DataFrame([
        launch_row("c1", "convert_ds1", "SUCCEEDED", "2026-12-01"),
        launch_row("a1", "align", "SUCCEEDED", "2026-12-02"),
        launch_row("a2", "align", "FAILED", "2026-12-05"),
        launch_row("n1", "count", "FAILED", "2026-12-03"),
        launch_row("n2", "count", "CANCELLED", "2026-12-04"),
        launch_row("x1", "retired", "SUCCEEDED", "2026-12-04"),
    ])
    counts = pd.DataFrame([{"run_name": "convert_ds1", "n_rows": 12, "n_samples": 6},
                           {"run_name": "align", "n_rows": 4, "n_samples": 1}])
    md = synapse.summary(project, runs, counts, dt.date(2026, 12, 11))
    lines = md.splitlines()
    assert lines[0] == "### Summary"
    assert lines[2] == ("As of 2026-12-11, **2 of 3 runs have succeeded.** "
                        "Not yet: `count` (cancelled, 2 launches).")
    assert lines[6:] == [
        "| `convert_ds1` | example-org/widgetseq 0123456 | DS1 | **Succeeded** | 1 | "
        "[2026-12-01](https://seqera/c1) | 12 rows, 6 samples |",
        "| `align` | example-org/widgetseq 1.0.0 | DS1 | **Succeeded** 2026-12-02; a later launch failed | 2 | "
        "[2026-12-05](https://seqera/a2) | 4 rows, 1 sample |",
        "| `count` | example-org/widgetseq 1.0.0 | DS2 | **Cancelled** | 2 | [2026-12-04](https://seqera/n2) | none |",
    ]


def test_summary_of_a_run_never_launched(project):
    runs = pd.DataFrame([launch_row("c1", "convert_ds1", "RUNNING", "2026-12-01")])
    md = synapse.summary(project, runs, pd.DataFrame(columns=["run_name", "n_rows", "n_samples"]),
                         dt.date(2026, 12, 11))
    assert "**0 of 3 runs have succeeded.** Not yet: `convert_ds1` (running, 1 launch), " \
           "`align` (not launched), `count` (not launched)." in md
    assert "| `convert_ds1` | example-org/widgetseq 0123456 | DS1 | Running | 1 |" in md
    assert "| `align` | example-org/widgetseq 1.0.0 | DS1 | Not launched | 0 |  | none |" in md


def test_results_page_opens_with_the_summary(project):
    md, _ = results_page(project, "syn1", "syn2", "### Summary\n\nAs of today.")
    assert md.startswith("### Summary\n\nAs of today.\n\nA made-up project for the harness's tests.\n\n"
                         "The summary is as of the day this page was written. Every table below")
