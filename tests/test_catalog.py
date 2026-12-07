import pytest

from harness import catalog as catalogs
from harness.catalog import CatalogTooNew
from harness.cli import main
from harness.config import ConfigError


def test_newer_catalog_is_refused_with_the_version(catalog_copy):
    (catalog_copy / "catalog.yml").write_text("harness: 9.0.0\n")
    with pytest.raises(CatalogTooNew, match="needs sage-seqera-harness 9.0.0 or later; this is 0.1.0"):
        catalogs.load(catalog_copy, harness="0.1.0")


def test_version_is_checked_before_fields(catalog_copy):
    (catalog_copy / "catalog.yml").write_text("harness: 9.0.0\n")
    pipeline = catalog_copy / "pipelines" / "example-org-widgetseq.yml"
    pipeline.write_text(pipeline.read_text() + "a_field_from_the_future: true\n")
    with pytest.raises(CatalogTooNew):
        catalogs.load(catalog_copy, harness="0.1.0")


def test_catalog_check_passes_the_fixture(capsys):
    from conftest import FIXTURES
    assert main(["catalog", "check", str(FIXTURES / "catalog")]) == 0
    assert capsys.readouterr().out == "ok\n"


def test_catalog_check_reports_every_problem(catalog_copy, capsys):
    pipeline = catalog_copy / "pipelines" / "example-org-widgetseq.yml"
    pipeline.write_text(pipeline.read_text().replace("reader: wide_csv", "reader: tsv").replace(
        "test: stub", "test: maybe"))
    workspace = catalog_copy / "workspaces" / "demo-lab.yml"
    workspace.write_text(workspace.read_text().replace("bucket: demo-lab-bucket", "bucket: s3://demo-lab-bucket"))
    assert main(["catalog", "check", str(catalog_copy)]) == 1
    out = capsys.readouterr().out.splitlines()
    assert [line.split(": Input")[0].split(": Value")[0] for line in out] == [
        "pipelines/example-org-widgetseq.yml: revisions.1.0.0.metrics.1.reader",
        "pipelines/example-org-widgetseq.yml: revisions.0123456789abcdef0123456789abcdef01234567.test",
        "workspaces/demo-lab.yml: bucket",
        "3 problems",
    ]


def test_workspace_name_must_match_its_file(catalog_copy):
    (catalog_copy / "workspaces" / "demo-lab.yml").rename(catalog_copy / "workspaces" / "other.yml")
    with pytest.raises(ConfigError, match="name is demo-lab, not other"):
        catalogs.load(catalog_copy, harness="0.1.0")


def test_pinned_catalog_is_cloned_once(project, tmp_path, monkeypatch):
    calls = []

    def clone(args, **kwargs):
        calls.append(args)
        dest = args[-1]
        import pathlib
        pathlib.Path(dest).mkdir(parents=True)
        (pathlib.Path(dest) / "catalog.yml").write_text("harness: 0.1.0\n")
        return type("Done", (), {"returncode": 0, "stderr": ""})()

    monkeypatch.setattr(catalogs.subprocess, "run", clone)
    first = catalogs.locate(project, cache=tmp_path)
    second = catalogs.locate(project, cache=tmp_path)
    assert first == second == tmp_path / "v0.0.1"
    assert len(calls) == 1
    assert calls[0][:7] == ["git", "clone", "--quiet", "--depth", "1", "--branch", "v0.0.1"]
