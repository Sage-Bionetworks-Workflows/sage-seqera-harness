import pytest

from harness.config import ConfigError, load_project, resolve, run_params


def test_fixtures_load(project, catalog):
    assert set(project.runs) == {"convert_ds1", "align", "count"}
    assert catalog.workspaces["demo-lab"].shared
    assert catalog.pipeline("example-org/widgetseq") is not None
    assert resolve(project, catalog) == []


def test_run_pipeline_parses(project):
    run = project.runs["align"]
    assert (run.pipeline_name, run.revision) == ("example-org/widgetseq", "1.0.0")


def test_missing_preset_is_named(project_copy, catalog):
    runs = project_copy / "runs.yml"
    runs.write_text(runs.read_text().replace("presets: [ref-a]", "presets: [ref-a, ref-missing]"))
    problems = resolve(load_project(project_copy), catalog)
    assert problems == ["runs.yml: align: example-org/widgetseq@1.0.0 offers no preset ref-missing"]


def test_every_unknown_name_is_reported_at_once(project_copy, catalog):
    runs = project_copy / "runs.yml"
    text = runs.read_text()
    text = text.replace("@1.0.0\n  presets", "@9.9.9\n  presets")
    text = text.replace("after: [convert_ds1]", "after: [nowhere]")
    text = text.replace("pipeline: example-org/widgetseq@1.0.0\n  dataset: DS2",
                        "pipeline: example-org/gadgets@1.0.0\n  dataset: DS2")
    runs.write_text(text)
    problems = resolve(load_project(project_copy), catalog)
    assert len(problems) == 3
    assert any("no revision 9.9.9" in p for p in problems)
    assert any("after names nowhere" in p for p in problems)
    assert any("pipeline example-org/gadgets is not in the catalog" in p for p in problems)


def test_bad_run_fields_are_reported(project_copy):
    (project_copy / "runs.yml").write_text("Bad-Name:\n  pipeline: no-revision\n  outdir: x\n")
    with pytest.raises(ConfigError) as e:
        load_project(project_copy)
    text = "\n".join(e.value.problems)
    assert "name" in text and "pipeline" in text and "dataset" in text


def test_yaml_1_1_float_is_a_string(project):
    assert run_params(project, "align")["gsize"] == "2.7e9"
