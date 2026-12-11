# sage-seqera-harness requirements

`sage-seqera-harness` is the tool Sage uses to run other groups' pipelines on its Seqera Platform and record the results in Synapse. NAMHub is the first project on it; NYU, with at least two pipelines of its own, is the second. The harness launches a run, checks it before launching, watches it, records it and its QC metrics in Synapse, and chains runs that read each other's outputs. Every launch it makes is also a SeqeraKit file, so anyone at Sage can rerun it with Seqera's own tooling and no harness. Nothing goes through `orca-recipes`. The harness knows nothing about any one assay, consortium or pipeline: pipelines are described in a catalog, and projects in their own repositories.

The code that already does this is `scripts/launch.sh` and `scripts/synapse_tables.py`, in `nf-namhub-processing`. Almost all of it is generic. What ties it to NAMHub is a set of constants and `case` arms: the workspace and bucket names, the Synapse project, the `run_config` table of pipelines and revisions, the `DATASETS` map, where each pipeline publishes its MultiQC data, and the wiki's section list. The harness takes those out into files, so a new project is a repository of configuration and a new pipeline is one catalog file, with no change to the harness's code.

Why the harness holds these positions is in [the constitution](constitution.md); this document states what it does, each mechanism once. The phases at the end are the delivery order: each is specified with Spec Kit when it is next, and what its spec settles that outlasts it comes back here as the current design.

## Four repositories

| Repository | Holds | From `nf-namhub-processing` |
|---|---|---|
| **`sage-seqera-harness`**, new | The Python package: launch, check, watch, resume, record runs and metrics, write the wiki, render SeqeraKit files. The schemas the catalog and project files are validated against. The Nextflow config every launch carries. Its constitution and these requirements. | `scripts/launch.sh`, `scripts/synapse_tables.py`, `conf/retries.config`, `docs/` |
| **`test-seqera-catalog`**, the catalog | One file per pipeline: how it runs at Sage, revision by revision. One file per workspace. | `run_config`, the comments in `params/*.yml` that are true of the pipeline rather than the project, `MULTIQC_JSON`, `FASTQC_RENAMED`, `ARC_COUNT_DIR`, `conf/nxf_*.pre-run.sh` |
| **One per project**, named `<project>-seqera-runs`, starting with `namhub-seqera-runs` | Its runs, samplesheets, science params, its own Nextflow config, its Synapse project, and its plan and running notes. | `params/` and `samplesheets/` less the `temposeq`, `cell_qc` and `report` files, `conf/macs2_nolambda.config`, plan.md, running.md |
| **`nf-namhub-processing`**, as it is | The `cell_qc`, `temposeq` and `report` pipeline, outside this delivery, with its tests, CI and the parts of plan.md that describe it. | everything the other rows do not take |

`orca-recipes/namhub_processing_configs.yaml` and the `temposeq`, `cell_qc` and `report` params files and samplesheets are deleted, with no copy anywhere. Each new repository starts with a copy of `LICENSE`, `.pre-commit-config.yaml`, `.github/CODEOWNERS` and the pull request template, and a README of its own, as a plain first commit with no history; `nf-namhub-processing`'s README is rewritten for the pipeline alone.

### The NAMHub pipeline is not part of this delivery

`nf-namhub-processing` overlaps QC work owned elsewhere at Sage, so the harness and the NAMHub project neither include nor depend on it. It keeps its name, its history and the pipeline, with the parts of plan.md that describe it (its interface, phase 6's internals, phase 7's tests); everything else leaves it for the other repositories.

The NAMHub project carries the runs of pipelines in the catalog: the four nf-core pipelines and nf-sra2fastq, all four conversion runs among them. Its `temposeq`, `cell_qc` and `report` runs are not carried over, and neither is the code in `synapse_tables.py` that serves only them: publishing the `report` run's MultiQC report and its PDF to the Reports folder, which is all that needs Playwright; the thresholds and `passes` verdicts on `temposeq` and `cell_qc` metrics, which read `thresholds/`; their wiki sections; and the wiki introduction's link to `nf-namhub-processing`. The `threshold`, `passes` and `lab_value` columns stay in the `metrics` table, empty until a reader fills them.

The NAMHub project records into `syn78863078`, into the `runs` and `metrics` tables already there, and `harness wiki` writes its Results page over the one there. Phase 2 deletes the `runs` and `metrics` rows of the runs not carried over, so the page lists only runs the project carries. The Reports folder stays as it is; nothing in the harness reads or writes it, and the page does not link it.

## Concepts

Four nouns. Every file the harness reads is one of them.

- **Workspace**, in the catalog: a Seqera workspace and what comes with it. Its organization and name, its ID, its API endpoint, its bucket, the compute environment launches use (for `complementaire-project`, its primary, which `launch.sh` launches into by naming none), the name of the AWS credential Data Explorer writes with, and whether more than one project shares it.
- **Pipeline**, in the catalog: a repository, and per pinned revision the Nextflow version and any environment the pre-run script sets, the Nextflow config every launch of it carries, the names of its input and output params, its samplesheet schema if it has one, the samplesheet column that names a sample and the name the pipeline gives a sample's rows, the presets it offers, and where it publishes its metrics and how to read them. A pipeline that runs one of several workflows chosen by a param, as nf-synapse does with `entry`, names its workflows in its one file, each with the params that select it and its own input and output params; a run names one as `nf-synapse:synindex@<revision>`.
- **Project**, in its own repository: a body of work for one group. Its name, its workspace, its Synapse project (where the `runs` and `metrics` tables and the Results wiki live), the bucket prefixes its samplesheets, outputs and test launches go under, the catalog and harness versions it pins, and its runs.
- **Run**, in a project: one launch configuration. A name, a pipeline at a revision, a samplesheet unless its pipeline takes none, the run's params, any Nextflow config of its own, the dataset it covers, and the runs it waits on. The name is the key everywhere: the samplesheet file, the params file, the `run_name` column in Synapse, and the Seqera run name, which carries the project's name in front on a shared workspace.

A **preset** is a named block of params a catalog entry offers for a revision: the GRCh38 reference paths on Sage's igenomes mirror for `nf-core/rnaseq` 3.26.0, with the comment that says why there is no `star_index` and why `skip_biotype_qc` is on. A run names the presets it uses and adds its own params over them. This is where knowledge that is true for every project at Sage goes, so the next project does not rediscover that STAR 2.7.11b refuses the mirror's index.

Params resolve in one order: the params that select a pipeline's workflow, then the presets a run names, in order, then the run's own params file, then `input` and `outdir`, which the harness supplies. A later value replaces an earlier one; the harness prints the resolved params on `--dry-run` and names which file each value came from.

The harness reads every YAML file with YAML 1.1 rules, as Nextflow does, so a value means to the harness what it means to the pipeline: `2.7e9` is a string to both, which is why `params/atacseq.yml` writes `macs_gsize` out in full. It writes the resolved params as JSON, so nothing is reinterpreted on the way to Nextflow.

## Files

### The harness

```
pyproject.toml, uv.lock
src/harness/
  cli.py              the commands below
  config.py           pydantic models for catalog, workspace and project files; loads and validates them
  catalog.py          fetches the catalog at the ref a project pins, and caches it
  seqera.py           Seqera calls: SeqeraKit for anything that changes the workspace, the REST API for reads
  launch.py           check, upload, launch, resume, watch
  synapse.py          the runs and metrics tables, the Results wiki
  metrics/            one module per reader: multiqc, mqc_tsv, wide_csv, sra2fastq_manifest
  seqerakit.py        renders a run as a SeqeraKit launch file
conf/
  retries.config      carried by every launch, ahead of the pipeline's and the run's config
.github/workflows/
  ci.yml              pytest and the pre-commit hooks on every pull request
  check-project.yml   a reusable workflow that runs `harness check --offline` in a project repository's CI
tests/                pytest, against a fixture catalog and a fixture project
```

### The catalog

```
catalog.yml           the oldest harness version that reads this catalog
pipelines/
  nf-core-rnaseq.yml, nf-core-atacseq.yml, nf-core-scrnaseq.yml, nf-core-scdownstream.yml
  nf-sra2fastq.yml, nf-synapse.yml
workspaces/
  complementaire-project.yml
```

Its CI validates every file with `harness catalog check`. It is tagged, and a change to an entry is a new tag. A harness older than the version `catalog.yml` names refuses to load the catalog and says which version it needs, so a project that moves its catalog pin past what its harness reads learns to move the harness pin too.

### A project

```
project.yml          name, workspace, Synapse project, bucket prefixes, the Results page, harness and catalog pins
runs.yml             every run
params/<run>.yml, samplesheets/<run>.csv, conf/<name>.config
plan.md, running.md
pyproject.toml       pins sage-seqera-harness at a tag, so `uv run harness` is that version
```

Every config file is YAML, with comments kept: the comments in today's `params/*.yml` are the record of why each value is what it is, and they move with the values, into the catalog when they are true of the pipeline at Sage and into the project when they are true of the project. There are no pre-run script files in any repository: the harness writes `export NXF_VER=...` and any other variables from the catalog entry, into the file a SeqeraKit `pre-run` key names.

### A catalog entry

```yaml
# pipelines/nf-core-rnaseq.yml
repository: https://github.com/nf-core/rnaseq
input_param: input
outdir_param: outdir
sample_column: sample           # nf-core/atacseq adds sample_name: "{sample}_REP{replicate}"
revisions:
  "3.26.0":
    nxf_ver: 25.10.4            # rnaseq 3.26.0 needs >= 25.04.3
    samplesheet_schema: assets/schema_input.json
    presets:
      GRCh38-sage-igenomes:
        fasta: s3://sage-igenomes/igenomes/Homo_sapiens/NCBI/GRCh38/Sequence/WholeGenomeFasta/genome.fa
        gtf: s3://sage-igenomes/igenomes/Homo_sapiens/NCBI/GRCh38/Annotation/Genes/genes.gtf
        gene_bed: s3://sage-igenomes/igenomes/Homo_sapiens/NCBI/GRCh38/Annotation/Genes/genes.bed
        # No star_index: the mirror's was built by STAR 2.7.4a, which 2.7.11b refuses.
        save_reference: true
        # The NCBI GTF has no gene_type or gene_biotype for featureCounts to group by.
        skip_biotype_qc: true
    metrics:
      # The folder is named for the run's aligner, which is the project's param.
      - reader: multiqc
        path: multiqc/*/multiqc_report_data/multiqc_data.json
```

A metrics entry names a reader and a path under the run's outdir. `*` in a path matches any one folder or file name, because where a pipeline publishes often follows a run's params: `multiqc/star_salmon/` is named for `aligner: star_salmon`, and nf-core/atacseq's `multiqc/narrow_peak/` for `narrow_peak: true`, both of them the project's choices. A `multiqc` or `sra2fastq_manifest` path must match exactly one file; when it matches none or several, the harness loads nothing, keeps what the run has recorded, and names the files it found. `mqc_tsv` and `wide_csv` read every file the path matches, as `cellrangerarc/count/*/outs/summary.csv` reads one summary per sample. An entry may also give `source`, the label recorded for a reader whose files carry none (`Cell Ranger ARC summary`); `sample_column`, for `wide_csv` (`Sample ID`); and `fastqc_renamed: true`, on a `multiqc` entry for an `nf-core/scrnaseq` revision whose FastQC rows are named `<sample>_<n>.gz`.

### A run

```yaml
# runs.yml, in namhub-seqera-runs
rnaseq:
  pipeline: nf-core/rnaseq@3.26.0
  presets: [GRCh38-sage-igenomes]
  dataset: GSE195688
  outdir: rnaseq_GRCh38
  after: [sra2fastq_gse195688]
```

`params/rnaseq.yml` then holds only what is NAMHub's: `aligner` and the lab's Salmon flags.

### The Results page

```yaml
# project.yml, in namhub-seqera-runs
wiki:
  introduction: |
    Public GEO deposits from two Complement-ARIE Technology Development Centers, ...
  sections:
    - title: Conversions
      description: Read length and size of every FASTQ nf-sra2fastq published.
      runs: [sra2fastq_*]
      columns: [dataset, sample, metric, value]
    - title: "Bulk RNA-seq: GSE195688, nf-core/rnaseq"
      runs: [rnaseq]
```

Every page opens with a summary of which runs have worked, as of the day `harness wiki` writes it: a sentence counting the runs in `runs.yml` that have a succeeded launch and naming those that do not, then a row per run with its pipeline, dataset, result, number of launches, a link to its latest launch on Seqera, and how many metrics rows and samples are loaded for it. Then come the project's introduction, a paragraph the harness writes linking the `runs` and `metrics` tables, and the Runs table, and ends with each run's metrics across its samples. The sections come between, in order, each a live query of the `metrics` rows of the runs it names; `*` in a run name matches any characters. A section's columns default to `sample, source, metric, value, text_value, run_date`.

## Commands

`uv run harness <command> ...`, from the root of a project repository, or anywhere with `--project DIR`.

| Command | Does |
|---|---|
| `check [--offline] [RUN...]` | Offline: every file parses and validates, every run's pipeline, revision and preset exist in the pinned catalog, every `after` names a run. Online as well: every path on the workspace bucket that a samplesheet names exists, and the samplesheet passes the pipeline's own schema at the pinned revision, where the catalog names one. Data Explorer browses only the workspace's own data links, so paths on other buckets, such as `s3://sra-pub-run-odp`, are listed as unchecked. The schema check reads each cell as the type the schema gives it, and leaves nf-schema's own keywords (`exists`, `format: file-path`, `meta`) to the pipeline. |
| `launch [--after ID] [--dry-run] RUN...` | What `launch.sh` does today, for the project's workspace. `--dry-run` prints each run's SeqeraKit launch file. |
| `resume ID RUN` | What `launch.sh --resume` does today, refusing when the run's pinned revision is not the one the resumed run ran, since a relaunch runs the old commit. It is the one launch that is not a SeqeraKit file: SeqeraKit's YAML has no relaunch. |
| `test RUN` | Launches the run's pipeline, revision and config with `-profile test,sage` and only `outdir` set, or a stub run for a pipeline whose catalog entry says its test profile is a stub fixture. A new pipeline or revision proves its launch path with this before real data goes through. The launch takes the test name under *What follows*, writes under the project's test prefix and is not recorded in Synapse, so the active-run refusal and `{run:...}` references only ever see real launches. |
| `sync [--wait]`, `refresh`, `ended ID` | What `synapse_tables.py` does today. |
| `refresh --dry-run` | Reads the metrics of each run's latest succeeded launch as `refresh` would, and prints where they differ from the rows the `metrics` table holds for the run, writing nothing. A change to a reader or a catalog entry is checked with this before `refresh` replaces what is recorded. |
| `wiki` | Writes the project's Results page from `project.yml`'s `wiki` block. |
| `seqerakit [--out DIR] RUN...` | Writes each run's SeqeraKit launch file, with its params file, its Nextflow config and, where the catalog sets environment variables, its pre-run script beside it: the run as `seqerakit <file>` launches it, with no harness. The samplesheet is not among them: the file launches against the samplesheet the harness uploaded to the bucket. |
| `catalog check [DIR]` | Validates a catalog checkout; the catalog's CI runs it. |

The Seqera token stays in `TOWER_ACCESS_TOKEN`. The workspace ID and endpoint come from the workspace file, so one shell can launch into more than one workspace.

## What follows

- **A project pins two versions**: the harness in its `pyproject.toml` and the catalog in `project.yml`. A run launched today and relaunched in a year resolves the same params, because neither moves under it. A project takes a new pipeline revision or preset by moving its catalog pin.
- **SeqeraKit for writes, the REST API for reads.** Launching, relaunching and uploading a samplesheet through Data Explorer go through SeqeraKit, Seqera's maintained wrapper around `tw`, which Sage's workflows team has pointed people to since py-orca was deprecated in November 2026. It returns each `tw` call as parsed JSON, where `launch.sh` scrapes `tw`'s tables with awk and the run ID with a regex. Its Python API runs each call as a `tw` subprocess, which is wasteful in a watch loop that polls every run every minute, and `tw` does not return task scripts, which the FastQC renaming for `nf-core/scrnaseq` reads. So status, tasks and logs come from the REST API, which `synapse_tables.py` already calls for the same reasons.
- **A launch is a file anyone at Sage can run.** The harness builds every launch as a SeqeraKit `launch:` block and runs that, so the file `harness seqerakit` writes is exactly what `harness launch` did. A run handed to someone without the harness, or kept for the record, is that file and the files beside it.
- **Metrics come from readers the catalog names, not from code per pipeline.** A pipeline that writes MultiQC data or `_mqc.tsv` tables gets its metrics recorded without a line of harness code; the catalog gives the path. The readers are today's functions, generalized: `multiqc` (both JSON layouts), `mqc_tsv`, `wide_csv` (one row per sample, a named sample column: Cell Ranger ARC's `summary.csv` is one), `sra2fastq_manifest`. The FastQC renaming fix is a reader option the catalog switches on for the `nf-core/scrnaseq` revisions that need it.
- **Each project has its own tables in its own Synapse project**, with today's columns. `dataset` comes from the run, not from a map in the code, and `samples` from the column the catalog names, under the name the pipeline gives each row. The `runs` table keeps every launch; the `metrics` table holds each run's latest succeeded launch, so a run launched again shows its samples once on the Results page. Loading a launch's metrics replaces those of every launch of its run, and a launch that a later succeeded launch supersedes is not loaded. A cross-project view, if one is wanted, is a Synapse view over the projects' tables.
- **Run names are unique within a project.** On a workspace whose file marks it shared, the Seqera run name is `<project>_<run>`, and a test launch's `<project>_test_<run>`; otherwise they are `<run>` and `test_<run>`, as NAMHub's are. The `run_name` column holds `<run>` either way, since each project has its own tables. The refusal to launch a run whose name is already active compares Seqera run names.
- **Sage-wide config is the harness's.** `conf/retries.config` goes ahead of everything on every launch. A pipeline's own required config (the catalog's) goes next, then the run's: NAMHub's `conf/macs2_nolambda.config` is the project's, because it follows one lab's MACS2 call.
- **Harness CI cannot see projects.** It tests against a fixture catalog and project. Each project repository runs the harness's reusable `check-project.yml` workflow, so a project finds out a harness or catalog change breaks it when it moves its pin. The harness and the catalog are public repositories, as nf-sra2fastq is, so that workflow installs one and fetches the other with no credentials.
- **Staging and indexing are pipelines.** nf-synapse's `synstage` and `synindex` are workflows of its catalog entry, and a project runs them like any other run, chained with `after`. They come in with Phase 3, because each reads another run's outputs.

## What a pipeline needs to run under the harness

This is the list to hand NYU, and the checklist for adding any pipeline to the catalog.

1. A git repository Seqera can reach, public or through a credential in the workspace, and a tag or commit to pin.
2. One samplesheet param and one output-directory param. They need not be called `input` and `outdir`; the catalog names them.
3. It runs under `-profile sage`: nf-core pipelines and anything built from the nf-core template include nf-core/configs already. Anything else needs either that include or the equivalent config in its catalog entry.
4. A test profile on small data, or a stub run, so `harness test` can prove the launch path before real data goes through.
5. Its QC as MultiQC data, `_mqc.tsv` tables, or a per-sample CSV, so a reader can record it. Anything else is a new reader, which is new harness code and should be rare.
6. Containers the compute environment can pull.

A pipeline missing 2, 3 or 5 still runs; the gaps are recorded in its catalog entry and closed there, not in the harness.

## Phases

### Phase 1: the harness's repository

Create `sage-seqera-harness` with `docs/` from `nf-namhub-processing`, the files every new repository starts with, and a `.gitignore` for Spec Kit's scaffolding and `specs/`. The harness's Spec Kit work moves to its checkout, and `docs/` and those `.gitignore` lines leave `nf-namhub-processing`.

Acceptance: `sage-seqera-harness` holds the constitution and these requirements, and `nf-namhub-processing` holds neither and is otherwise unchanged.

### Phase 2: the harness, the catalog and the NAMHub project

Write `config.py` and `catalog.py`; create `test-seqera-catalog` with entries for the five pipelines NAMHub runs and the `complementaire-project` workspace; create `namhub-seqera-runs` from `nf-namhub-processing`'s `params/`, `samplesheets/`, `conf/macs2_nolambda.config`, plan.md and running.md. running.md is rewritten for the harness: it says how to launch, test, resume and record runs with `uv run harness`, and nothing of the DAG factory, `launch.sh`, `synapse_tables.py`, the `report` run or Playwright. No comment in it or in the params files points at `orca-recipes/namhub_processing_configs.yaml`. Write the rest of the package from `launch.sh` and `synapse_tables.py`, reading those files. `after` is checked by `check` and shown by `--dry-run`; a launch waits only on `--after ID`, as `launch.sh` does. The `temposeq`, `cell_qc` and `report` rows are deleted from `syn78863078`'s `runs` and `metrics` tables, once by hand.

Once one real NAMHub run has launched, ended and been recorded by the harness, everything that left `nf-namhub-processing` is deleted from it: `scripts/`, `conf/retries.config`, the `conf/nxf_*.pre-run.sh` scripts, what `namhub-seqera-runs` took, the project's parts of plan.md, `orca-recipes/`, and the `temposeq`, `cell_qc` and `report` params files and samplesheets.

The harness's and the catalog's first tags are both `v0.1.0`, and the catalog's `catalog.yml` names harness `v0.1.0`. `namhub-seqera-runs` pins both.

Acceptance: the NAMHub project's CI passes `check-project.yml`; the catalog's CI passes `catalog check`; and one real NAMHub run launches, ends and is recorded by the harness.

### Phase 3: runs that read other runs

`scdownstream` names `scrnaseq`'s outputs by a bucket path written by hand, which is wrong as soon as `scrnaseq`'s outdir changes. A samplesheet value may instead be `{run:scrnaseq}/cellranger/count/E59_EP/outs/filtered_feature_bc_matrix.h5`, which the harness resolves at launch to the outdir of that run's latest succeeded launch, from the `runs` table. An `after` on a run implies waiting on the referenced run's latest launch, so `--after ID` becomes the exception.

Within one `harness launch`, a run whose `after` names another run in the same command is held: its checks and its launch wait until that run has succeeded, so its bucket check sees the files the upstream run wrote. Held runs exist only in the harness process; if it exits first, they are not launched, and it says which were waiting.

nf-synapse joins the catalog here, its `synstage` and `synindex` workflows each a run like any other. `synindex` takes no samplesheet and writes to Synapse rather than a bucket: its workflow has no input or output param, so the harness uploads nothing and supplies neither, and its `s3_prefix` and `parent_id` are run params, with `s3_prefix` written as `{run:sra2fastq_gse195688}/fastq/`, since a `{run:...}` reference may stand in a params value as well as a samplesheet cell. `synstage` writes a samplesheet of staged paths, and a run that reads it gives `{run:<synstage run>}/` and that file's name as its input, in place of a samplesheet in the project; the harness checks that file and reads its samples where it lies on the bucket, and uploads nothing.

Acceptance: `scdownstream` launches from a samplesheet with no bucket paths in it, and a `synindex` run indexes a conversion run's FASTQs into the project's Synapse project with no bucket path written by hand.

### Phase 4: a second project

It starts by collecting, for each of NYU's two pipelines, the answers to the list above: its repository, whether it is built from the nf-core template, how it emits QC, and which workspace it runs in. Then each is onboarded: one catalog entry each, NYU's workspace file if it is a new one, and `nyu-seqera-runs`. Anything that needs a change to the harness's code to onboard is a gap in the harness, fixed there rather than worked around in the project.

Acceptance: each NYU pipeline passes `harness test` on Seqera and one real run of each is recorded in NYU's Synapse project.

## Out of scope, on purpose

- **`orca-recipes`**, its DAG factory and Airflow, as the [constitution](constitution.md) says.
- **`nf-namhub-processing`**: no work on it past what leaves it, and no NAMHub runs of it.
- **A scheduler.** The harness launches by hand and chains runs with `after`; nothing runs on a timer.
- **Generating samplesheets from Synapse annotations**, and any Synapse-triggered launch.
- **A web interface.** The Results wiki and the Seqera UI are the views.
- **A command runner** such as `just`. The work is Python, and `uv run harness` is already one command.
