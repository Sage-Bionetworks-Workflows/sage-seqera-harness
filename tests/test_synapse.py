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
