# sage-seqera-harness

Runs other groups' pipelines on Sage's Seqera Platform and records the results in Synapse: it checks a run, launches it, watches it, records it and its QC metrics, and chains runs that read each other's outputs. Pipelines are described in a catalog and projects in their own repositories; the harness knows none of them.

## Install and run

A project repository pins the harness in its `pyproject.toml`, so from the project's root:

```bash
uv run harness check
uv run harness launch --dry-run <run>
uv run harness launch <run>
```

From anywhere else, name the project with `--project DIR`:

```bash
uv run harness --project ~/code/<project>-seqera-runs check --offline
```

`--catalog DIR` reads a local catalog checkout in place of the tag `project.yml` pins, for working on the catalog; `harness catalog check [DIR]` validates one.

| Command | Does |
|---|---|
| `check [--offline] [RUN...]` | Checks the files against the catalog; online, also the samplesheets' bucket paths and schemas. |
| `launch [--after ID] [--dry-run] RUN...` | Checks, launches, watches and records runs. |
| `resume ID RUN` | Relaunches an ended run, reusing its cached tasks. |
| `test RUN` | Launches the run's pipeline on its test profile. |
| `seqerakit [--out DIR] RUN...` | Writes each run's SeqeraKit launch file, which `seqerakit` runs with no harness. |
| `sync [--wait]`, `refresh [--dry-run]`, `ended ID` | Records runs' ends and metrics in Synapse. |
| `wiki` | Writes the project's Results page. |

Commands that call Seqera need `TOWER_ACCESS_TOKEN`; the workspace's ID and endpoint come from the catalog. Commands that record in Synapse need `SYNAPSE_AUTH_TOKEN` or `~/.synapseConfig`.

A project's CI runs `.github/workflows/check-project.yml` at the harness tag it pins.

## Developing

```bash
uv sync
uv run pytest
```

The tests run against a fixture catalog and project in `tests/fixtures/`, with Seqera and Synapse replaced by fakes; none reaches either.

What the harness does is in [docs/requirements.md](docs/requirements.md), and why in [docs/constitution.md](docs/constitution.md).
