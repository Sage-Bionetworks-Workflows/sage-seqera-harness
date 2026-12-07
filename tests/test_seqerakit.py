import yaml

from harness import launch as launches
from harness import seqerakit
from harness.cli import main
from conftest import FIXTURES


def test_seqerakit_writes_what_the_dry_run_prints(project, catalog, tmp_path, capsys):
    assert main(["--project", str(FIXTURES / "project"), "--catalog", str(FIXTURES / "catalog"),
                 "seqerakit", "--out", str(tmp_path), "align"]) == 0
    capsys.readouterr()
    launches.describe(launches.build_launch(project, catalog, "align"), "dry run")
    printed = capsys.readouterr().out.split("-- launch.yml\n")[1].split("-- params.json")[0]
    assert printed == (tmp_path / "align" / "launch.yml").read_text()
    assert sorted(p.name for p in (tmp_path / "align").iterdir()) == [
        "launch.yml", "nextflow.config", "params.json", "pre-run.sh"]


def test_launch_file_is_a_seqerakit_launch_block(project, catalog, tmp_path):
    seqerakit.write(launches.build_launch(project, catalog, "align"), tmp_path)
    block = yaml.safe_load((tmp_path / "launch.yml").read_text())["launch"][0]
    assert block == {
        "name": "demo_align",
        "workspace": "Example-Org/demo-lab",
        "pipeline": "https://github.com/example-org/widgetseq",
        "revision": "1.0.0",
        "profile": "sage",
        "params-file": "params.json",
        "config": "nextflow.config",
        "pre-run": "pre-run.sh",
        "compute-env": "demo-ce",
    }
    assert (tmp_path / "pre-run.sh").read_text() == "export NXF_VER=25.10.4\n"


def test_commit_revision_stays_a_string(project, catalog, tmp_path):
    seqerakit.write(launches.build_launch(project, catalog, "convert_ds1"), tmp_path)
    block = yaml.safe_load((tmp_path / "launch.yml").read_text())["launch"][0]
    assert block["revision"] == "0123456789abcdef0123456789abcdef01234567"
    assert (tmp_path / "pre-run.sh").read_text() == "export NXF_VER=26.04.9\nexport NXF_SYNTAX_PARSER=v1\n"


def test_revision_with_no_variables_gets_no_pre_run(project, catalog, tmp_path):
    revision = catalog.pipeline("example-org/widgetseq").revisions["1.0.0"]
    revision.nxf_ver = None
    written = seqerakit.write(launches.build_launch(project, catalog, "align"), tmp_path)
    assert [p.name for p in written] == ["launch.yml", "params.json", "nextflow.config"]
    assert "pre-run" not in (tmp_path / "launch.yml").read_text()
