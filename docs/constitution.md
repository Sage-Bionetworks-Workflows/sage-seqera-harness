<!-- Sync Impact Report: 1.0 candidate, unratified; pre-1.0 amendments are plain edits (see Governance). -->

# sage-seqera-harness Constitution

sage-seqera-harness is the tool Sage uses to run other groups' pipelines on its Seqera Platform
and record the results in Synapse. It checks a run before launching it, launches it, watches it,
records it and its QC metrics, and chains runs that read each other's outputs.

This document says why the harness holds the positions it holds; the maintainer set each of
them. What the harness does as a result is stated once, precisely, in
[the requirements](requirements.md); feature specs say which slice is built next. Where this
document and the requirements disagree, this document wins and the requirements are corrected.

## Core Principles

### I. The Harness Knows No Pipeline

The harness MUST NOT hold anything true of one assay, consortium, pipeline or project. What a
pipeline needs to run at Sage lives in the catalog, one file per pipeline; what a project needs
lives in the project's own repository. A new pipeline is one catalog file and a new project is a
repository of configuration, with no change to the harness's code. When onboarding a pipeline or
project needs harness code, that is a gap in the harness, closed in general form, never a case
written for the one pipeline or project that exposed it.

Rationale: the scripts the harness grows from were almost entirely generic, and were tied to one
project only by constants and `case` arms. Each special case let back in is work the next project
redoes.

### II. Every Launch Is a File Anyone at Sage Can Run

Every launch the harness makes MUST be a SeqeraKit launch file, and the file the harness writes
for a run MUST be exactly what it launched. Someone at Sage without the harness, or a reader of
the record later, reruns a run with Seqera's own tooling and nothing else. A relaunch, which
SeqeraKit's file format cannot express, is the one exception.

Rationale: a launch only the harness can reproduce ties every run to the harness; a file is the
record and the handoff at once.

### III. Nothing Moves Under a Run

A project MUST pin the harness version and the catalog version it runs against, and a change to
the catalog MUST be a new catalog tag. A run launched today and relaunched a year later resolves
the same params, config and Nextflow version. A project takes a new pipeline revision, preset or
harness behaviour only by moving a pin. Values MUST mean to the harness what they mean to
Nextflow: configuration is read with YAML 1.1 rules, as Nextflow reads it, and resolved params
reach Nextflow as JSON, so nothing is reinterpreted on the way.

Rationale: keeping a launch's configuration in files is only worth it if the files reproduce the
launch.

### IV. Knowledge Lives Where It Is True

A value and the comment that says why it is what it is MUST travel together, to the one place
where the reason holds: the catalog, when it is true of a pipeline at Sage for every project (a
reference preset, a required Nextflow version); the project, when it is true of one group's
science (an aligner, one lab's peak-calling choice); the harness, when it is true of every launch
at Sage (the retry policy). No fact is kept in two of these places.

Rationale: the next project should not rediscover what an earlier one already learned, such as
that STAR 2.7.11b refuses the igenomes mirror's index.

### V. Test Before Real Data

A new pipeline or revision MUST prove its launch path on a test profile or a stub before real data
goes through it.

Rationale: the harness spends real compute and writes to shared records in Synapse; the cheapest
place to find a mistake is a test launch.

### VI. Seqera's Own Tools First

Calls to Seqera Platform MUST go through SeqeraKit wherever it is practical. Where another route
does a job better, it is put to the maintainer and recorded in the requirements before it is
used; reading run status, tasks and logs from the REST API is one such case, recorded there.

Rationale: SeqeraKit is Seqera's maintained wrapper around `tw`, and the one Sage's workflows team
points people to. Every other route is one more thing for the harness to keep working.

## Platform and Repository Constraints

- Nothing goes through `orca-recipes`: the harness renders no entries for its DAG factory, hands
  no runs to Airflow, and depends on neither.
- The harness is one Python package, run with uv as `uv run harness`.
- The harness and the catalog are public repositories, so a project's CI installs the one and
  fetches the other with no credentials. Neither holds a credential: the Seqera token stays in
  `TOWER_ACCESS_TOKEN`, and Synapse credentials in the user's Synapse configuration or
  `SYNAPSE_AUTH_TOKEN`.
- Each project records into its own Synapse project's tables. A view across projects is a Synapse
  view over their tables, never a table they share.
- Harness CI MUST NOT need a project: it tests against a fixture catalog and a fixture project.
  Each project checks itself against its pins with the harness's reusable workflow.

## Development Workflow

This project follows the standard Spec Kit flow: `/speckit-specify` to define a feature,
`/speckit-plan` to design it, `/speckit-tasks` to break it down, `/speckit-implement` to build
it. Deviations from that flow MUST be justified in the affected spec. The phases in the
requirements are the delivery order; a phase is specified when it is next.

Feature specifications, plans, task lists, and the research, data models and contracts written
alongside them are internal working documents. They MUST NOT be committed to this repository;
they live in `specs/`, which is ignored. What a spec settles that outlasts the feature belongs in
the requirements, stated as the current design.

**Constitutional review.** Every plan MUST include a check against these principles. Violations
MUST be either corrected or recorded in the plan with an explicit justification. A violation that
is neither corrected nor justified blocks implementation.

**Pre-ratification practice.** This project has one developer. Until ratification, the
requirements and this document are revised freely, as plain edits. A design reversal carries no
obligation to document the prior approach or record a rationale unless it is explicitly flagged
as worth remembering.

## Governance

This constitution supersedes other practices and conventions in this repository. Where a
specification, plan, or agent instruction conflicts with it, this document wins and the
conflicting artifact MUST be corrected.

**Amendment procedure (pre-1.0).** Amendments are made by editing this file directly, with no
version bump, sync report, migration plan, or decision audit. A decision is written to
`docs/decisions.md` only when it is explicitly flagged as a course change worth remembering.

**Amendment procedure (after ratification).** Ratifying 1.0.0 activates full governance: semantic
versioning of this document, a sync impact report for every amendment, and a recorded rationale
for each principle change. TODO(RATIFICATION_DATE) is assigned at that point.

**Compliance.** Constitutional compliance is verified at planning time, not after the fact.
Complexity that cannot be justified against these principles MUST be removed rather than
documented.

**Version**: 1.0 candidate (unratified) | **Ratified**: TODO(RATIFICATION_DATE) | **Last Amended**: 2026-12-04
