import pytest

from fakes import FakeSeqera
from harness import metrics
from harness.config import MetricsEntry
from harness.metrics.mqc_tsv import mqc_tsv_rows
from harness.metrics.multiqc import fastqc_inputs, multiqc_rows, rename_fastqc
from harness.metrics.sra2fastq_manifest import manifest_rows
from harness.metrics.wide_csv import wide_csv_rows
from conftest import FIXTURES

M = FIXTURES / "metrics"


def test_multiqc_old_layout():
    assert multiqc_rows(M / "multiqc_old.json") == [
        ("FastQC", "A_1", "percent_duplicates", 12.5),
        ("FastQC", "A_1", "total_sequences", 1000.0),
        ("SAMtools (filtered)", "A", "mapped_reads", 900),
    ]


def test_multiqc_new_layout_falls_back_to_the_module():
    assert multiqc_rows(M / "multiqc_new.json") == [
        ("FastQC", "A_1", "percent_duplicates", 12.5),
        ("samtools", "A", "mapped_reads", 900),
        ("samtools", "A", "error_rate", None),
    ]


def test_fastqc_renaming():
    tasks = [{"process": "NFCORE:SCRNASEQ:FASTQC", "script": 'printf "%s %s\\n" A_S1_R1.fastq.gz A_1.gz A_S1_R2.fastq.gz A_2.gz | while read old new; do'}]
    names = fastqc_inputs(tasks)
    assert names == {"A_1": "A_S1_R1", "A_2": "A_S1_R2"}
    assert rename_fastqc([("FastQC", "A_1", "m", 1)], names) == [("FastQC", "A_S1_R1", "m", 1)]


def test_mqc_tsv():
    assert mqc_tsv_rows(M / "widget_mqc.tsv", "widget") == [
        ("widget", "A", "reads", "100"), ("widget", "A", "flag", "OK"),
        ("widget", "B", "reads", "50"), ("widget", "B", "flag", "LOW"),
    ]


def test_wide_csv():
    assert wide_csv_rows(M / "summary.csv", "Sample ID", "Widget summary") == [
        ("Widget summary", "A", "Estimated number of cells", "5000"),
        ("Widget summary", "A", "Pipeline version", "2.0.0"),
    ]


def test_manifest():
    assert manifest_rows(M / "fastq.csv", "conversion manifest") == [
        ("conversion manifest", "SRR0001", "read1_mean_length", "150"),
        ("conversion manifest", "SRR0001", "read1_size_bytes", "1000"),
        ("conversion manifest", "SRR0001", "read2_mean_length", "150"),
        ("conversion manifest", "SRR0001", "read2_size_bytes", "1100"),
        ("conversion manifest", "SRR0002", "read_mean_length", "75"),
        ("conversion manifest", "SRR0002", "read_size_bytes", "500"),
    ]


def test_star_matches_one_name_per_segment():
    seqera = FakeSeqera(files={
        "out/counts/A/summary.csv": M / "summary.csv",
        "out/counts/B/summary.csv": M / "summary.csv",
        "out/counts/B/deeper/summary.csv": M / "summary.csv",
        "out/qc/widget_mqc.tsv": M / "widget_mqc.tsv",
        "out/qc/notes.txt": None,
    })
    assert metrics.expand(seqera, "out", "counts/*/summary.csv") == ["out/counts/A/summary.csv", "out/counts/B/summary.csv"]
    assert metrics.expand(seqera, "out", "qc/*_mqc.tsv") == ["out/qc/widget_mqc.tsv"]
    assert metrics.expand(seqera, "out", "qc/absent.tsv") == []


def test_collect_reads_every_entry():
    seqera = FakeSeqera(files={
        "out/multiqc/narrow/multiqc_data/multiqc_data.json": M / "multiqc_old.json",
        "out/counts/A/summary.csv": M / "summary.csv",
        "out/qc/widget_mqc.tsv": M / "widget_mqc.tsv",
    })
    entries = [
        MetricsEntry(reader="multiqc", path="multiqc/*/multiqc_data/multiqc_data.json"),
        MetricsEntry(reader="wide_csv", path="counts/*/summary.csv", source="Widget summary", sample_column="Sample ID"),
        MetricsEntry(reader="mqc_tsv", path="qc/*_mqc.tsv"),
    ]
    rows = metrics.collect(entries, seqera, "out", "run1")
    assert len(rows) == 3 + 2 + 4
    assert ("widget", "B", "flag", "LOW") in rows  # mqc_tsv's source defaults to the file's name


@pytest.mark.parametrize("files, found", [
    ({}, "matched 0 files under out"),
    ({"out/multiqc/a/multiqc_data/multiqc_data.json": None, "out/multiqc/b/multiqc_data/multiqc_data.json": None},
     "matched 2 files under out: out/multiqc/a/multiqc_data/multiqc_data.json, out/multiqc/b/multiqc_data/multiqc_data.json"),
])
def test_multiqc_entry_must_match_one_file(files, found):
    entry = MetricsEntry(reader="multiqc", path="multiqc/*/multiqc_data/multiqc_data.json")
    with pytest.raises(metrics.NotLoaded, match=found.replace("(", r"\(")):
        metrics.collect([entry], FakeSeqera(files=files), "out", "run1")
