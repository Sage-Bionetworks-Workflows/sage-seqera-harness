import pytest

from fakes import ALIGN_INPUTS, FakeRecorder, FakeSeqera, no_sleep
from harness import launch as launches
from harness import seqerakit


def test_params_resolve_in_order_with_sources(project, catalog):
    item = launches.build_launch(project, catalog, "align")
    assert list(item.params) == ["fasta", "aligner", "gsize", "input", "outdir"]
    assert item.params["aligner"] == "bowtie2"  # the params file replaces the preset
    assert item.sources == {
        "fasta": "pipelines/example-org-widgetseq.yml (1.0.0 preset ref-a)",
        "aligner": "params/align.yml",
        "gsize": "params/align.yml",
        "input": "harness",
        "outdir": "harness",
    }
    assert item.params["input"] == "s3://demo-lab-bucket/sheets/demo/align/align.csv"
    assert item.params["outdir"] == "s3://demo-lab-bucket/results/align_v1/"


def test_run_without_params_file(project, catalog):
    item = launches.build_launch(project, catalog, "convert_ds1")
    assert list(item.params) == ["input", "outdir"]
    assert item.env == {"NXF_VER": "26.04.9", "NXF_SYNTAX_PARSER": "v1"}


def test_config_text_joins_retries_revision_and_run(project, catalog):
    item = launches.build_launch(project, catalog, "align")
    retries = launches.retries_config()
    revision = catalog.pipeline("example-org/widgetseq").revisions["1.0.0"].config
    run = (project.root / "conf/extra.config").read_text()
    assert item.config_text == f"{retries}\n{revision}\n{run}"
    assert item.config_sources == [
        "conf/retries.config (harness)",
        "pipelines/example-org-widgetseq.yml (1.0.0 config)",
        "conf/extra.config",
    ]


def test_run_names_on_shared_and_unshared_workspaces(project, catalog):
    assert launches.build_launch(project, catalog, "align").name == "demo_align"
    assert launches.build_launch(project, catalog, "align", test=True).name == "demo_test_align"
    catalog.workspaces["demo-lab"].shared = False
    assert launches.build_launch(project, catalog, "align").name == "align"
    assert launches.build_launch(project, catalog, "align", test=True).name == "test_align"


def test_test_launch_sets_only_outdir(project, catalog):
    item = launches.build_launch(project, catalog, "align", test=True)
    assert item.params == {"outdir": "s3://demo-lab-bucket/test-results/align/"}
    assert item.profile == "test,sage"
    assert item.samplesheet is None


def test_dry_run_prints_the_launch_file_seqerakit_writes(project, catalog, tmp_path, capsys):
    seqera = FakeSeqera(files=ALIGN_INPUTS)
    status = launches.launch(project, catalog, ["align"], seqera, dry_run=True, sleep=no_sleep)
    out = capsys.readouterr().out
    assert status == 0
    assert seqera.launch_files == [] and seqera.uploads == []
    printed = out.split("-- launch.yml\n")[1].split("-- params.json")[0]
    seqerakit.write(launches.build_launch(project, catalog, "align"), tmp_path)
    assert printed == (tmp_path / "launch.yml").read_text()
    assert "after: convert_ds1" in out
    assert '"bowtie2"    # params/align.yml' in out
    assert "unchecked (not on the workspace bucket): samplesheets/align.csv: s3://public-reads/fastq/B_1.fastq.gz" in out


def test_active_run_is_refused(project, catalog, capsys):
    seqera = FakeSeqera(files=ALIGN_INPUTS, active={"demo_align"})
    assert launches.launch(project, catalog, ["align"], seqera, sleep=no_sleep) == 1
    assert "a run named demo_align is already submitted or running" in capsys.readouterr().out
    assert seqera.launch_files == [] and seqera.uploads == []


def test_missing_bucket_path_stops_check(project, catalog):
    files = {k: v for k, v in ALIGN_INPUTS.items() if "SRR0002_2" not in k}
    result = launches.check(project, catalog, ["align"], FakeSeqera(files=files))
    assert result.problems == [
        "samplesheets/align.csv: s3://demo-lab-bucket/results/convert_ds1/fastq/SRR0002_2.fastq.gz is not on the bucket"
    ]
    assert result.unchecked == ["samplesheets/align.csv: s3://public-reads/fastq/B_1.fastq.gz"]


def test_offline_check_calls_nothing(project, catalog):
    assert launches.check(project, catalog, list(project.runs)).problems == []


def test_launch_uploads_launches_watches_and_records(project, catalog, capsys):
    seqera = FakeSeqera(files=ALIGN_INPUTS, statuses=["SUBMITTED", "RUNNING", "SUCCEEDED"])
    recorder = FakeRecorder()
    assert launches.launch(project, catalog, ["count"], seqera, recorder, sleep=no_sleep) == 0
    out = capsys.readouterr().out
    assert seqera.uploads[0][1] == "sheets/demo/count"
    assert "name: demo_count" in seqera.launch_files[0]
    assert "launched count: run1  https://seqera.example.org/orgs/Example-Org/workspaces/demo-lab/watch/run1" in out
    assert "run run1 (count): RUNNING" in out and "run run1 (count): SUCCEEDED" in out
    assert recorder.calls == [("launched", "run1", "count"), ("ended", "run1")]


def test_failed_run_prints_its_error_and_exits_1(project, catalog, capsys):
    seqera = FakeSeqera(
        files=ALIGN_INPUTS, statuses=["RUNNING", "FAILED"],
        tasks=[{"taskId": 7, "process": "WIDGET", "tag": "A", "status": "FAILED", "exitStatus": 1}],
        log=["N E X T F L O W", "ERROR ~ Error executing process > 'WIDGET (A)'", "Caused by:", "  boom",
             "Command executed:", "  widget --fast"],
    )
    assert launches.launch(project, catalog, ["count"], seqera, FakeRecorder(), sleep=no_sleep) == 1
    out = capsys.readouterr().out
    assert "  WIDGET (A): FAILED, exit 1" in out
    assert "  ERROR ~ Error executing process > 'WIDGET (A)'" in out and "  boom" in out
    assert "widget --fast" not in out


def test_recording_failure_does_not_stop_a_launch(project, catalog, capsys):
    class Broken(FakeRecorder):
        def launched(self, run_id, launch):
            raise RuntimeError("Synapse is down")

    seqera = FakeSeqera(files=ALIGN_INPUTS)
    assert launches.launch(project, catalog, ["count"], seqera, Broken(), sleep=no_sleep) == 0
    assert "recording in Synapse failed: RuntimeError: Synapse is down" in capsys.readouterr().out


def test_resume_refuses_another_revision(project, catalog, capsys):
    seqera = FakeSeqera(files=ALIGN_INPUTS, workflow={"revision": "0.9.0", "commitId": "abc"})
    assert launches.resume(project, catalog, "old1", "count", seqera, sleep=no_sleep) == 1
    assert "pins 1.0.0" in capsys.readouterr().out
    assert seqera.relaunches == []


def test_resume_relaunches_with_current_params(project, catalog):
    seqera = FakeSeqera(files=ALIGN_INPUTS, workflow={"revision": "1.0.0", "commitId": "abc"})
    recorder = FakeRecorder()
    assert launches.resume(project, catalog, "old1", "align", seqera, recorder, sleep=no_sleep) == 0
    run_id, name, profile, params = seqera.relaunches[0]
    assert (run_id, name, profile) == ("old1", "demo_align", "sage")
    assert '"aligner": "bowtie2"' in params
    assert recorder.calls[0] == ("launched", "run1", "align")


def test_stub_test_is_refused(project, catalog, capsys):
    assert launches.test(project, catalog, "convert_ds1", FakeSeqera(), sleep=no_sleep) == 1
    assert "stub" in capsys.readouterr().out


def test_test_launch_records_nothing(project, catalog):
    seqera = FakeSeqera()
    assert launches.test(project, catalog, "align", seqera, sleep=no_sleep) == 0
    assert "name: demo_test_align" in seqera.launch_files[0]
    assert "profile: test,sage" in seqera.launch_files[0]
    assert seqera.uploads == []


SCHEMA = {
    "items": {
        "type": "object",
        "properties": {
            "sample": {"type": "string", "pattern": "^\\S+$", "errorMessage": "Sample name cannot contain spaces"},
            "fastq_1": {"type": "string", "format": "file-path", "exists": True, "pattern": "^\\S+\\.f(ast)?q\\.gz$"},
            "replicate": {"type": "integer", "minimum": 1},
            "strandedness": {"type": "string", "enum": ["forward", "reverse", "auto"]},
        },
        "required": ["sample", "fastq_1"],
    }
}


@pytest.mark.parametrize("row, problem", [
    ({"sample": "A", "fastq_1": "s3://b/a.fastq.gz", "replicate": "1"}, None),
    ({"sample": "A B", "fastq_1": "s3://b/a.fastq.gz"}, "line 2: sample: Sample name cannot contain spaces"),
    ({"sample": "A", "fastq_1": ""}, "line 2: fastq_1 is required"),
    ({"sample": "A", "fastq_1": "s3://b/a.bam"}, "line 2: fastq_1: 's3://b/a.bam' does not match ^\\S+\\.f(ast)?q\\.gz$"),
    ({"sample": "A", "fastq_1": "s3://b/a.fq.gz", "replicate": "one"}, "line 2: replicate: 'one' is not integer"),
    ({"sample": "A", "fastq_1": "s3://b/a.fq.gz", "replicate": "0"}, "line 2: replicate: 0 is less than 1"),
    ({"sample": "A", "fastq_1": "s3://b/a.fq.gz", "strandedness": "up"},
     "line 2: strandedness: 'up' is not one of ['forward', 'reverse', 'auto']"),
])
def test_samplesheet_schema(row, problem):
    assert launches.check_samplesheet([row], SCHEMA) == ([problem] if problem else [])


def test_online_check_reads_the_pinned_schema(project, catalog):
    urls = []

    def fetch(url):
        urls.append(url)
        return SCHEMA

    result = launches.check(project, catalog, ["align"], FakeSeqera(files=ALIGN_INPUTS), fetch=fetch)
    assert urls == ["https://raw.githubusercontent.com/example-org/widgetseq/1.0.0/assets/schema_input.json"]
    assert result.problems == []
