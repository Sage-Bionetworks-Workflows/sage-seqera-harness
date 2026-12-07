"""Reads a run's metrics from its outdir, as its revision's metrics entries describe them."""

import fnmatch
import tempfile
from pathlib import Path

from harness.config import MetricsEntry
from harness.metrics.mqc_tsv import mqc_tsv_rows
from harness.metrics.multiqc import fastqc_inputs, multiqc_rows, rename_fastqc
from harness.metrics.rows import Row
from harness.metrics.sra2fastq_manifest import manifest_rows
from harness.metrics.wide_csv import wide_csv_rows

# Readers whose path must match exactly one file.
ONE_FILE = {"multiqc", "sra2fastq_manifest"}


class NotLoaded(Exception):
    """The run's metrics cannot be read as its entries say, so none are loaded."""


def expand(seqera, base: str, pattern: str) -> list[str]:
    """The bucket keys under base that a metrics path matches, browsing one segment at a time;
    `*` matches one folder or file name."""
    keys = [base.strip("/")]
    segments = pattern.strip("/").split("/")
    for i, segment in enumerate(segments):
        if i == len(segments) - 1 or any(c in segment for c in "*?["):
            keys = [f"{key}/{name}" for key in keys for name in seqera.browse(key)
                    if fnmatch.fnmatchcase(name, segment)]
        else:
            keys = [f"{key}/{segment}" for key in keys]
    return sorted(keys)


def read(entry: MetricsEntry, path: Path, seqera, run_id: str) -> list[Row]:
    if entry.reader == "multiqc":
        rows = multiqc_rows(path)
        if entry.fastqc_renamed:
            rows = rename_fastqc(rows, fastqc_inputs(seqera.tasks(run_id)))
        return rows
    if entry.reader == "mqc_tsv":
        return mqc_tsv_rows(path, entry.source or path.name.removesuffix("_mqc.tsv"))
    if entry.reader == "wide_csv":
        return wide_csv_rows(path, entry.sample_column, entry.source)
    return manifest_rows(path, entry.source)


def collect(entries: list[MetricsEntry], seqera, base: str, run_id: str) -> list[Row]:
    """Every row the entries read under the run's outdir. A `multiqc` or `sra2fastq_manifest` path
    that matches no file or several raises NotLoaded, naming what it found."""
    rows: list[Row] = []
    with tempfile.TemporaryDirectory() as tmp:
        for n, entry in enumerate(entries):
            keys = expand(seqera, base, entry.path)
            if entry.reader in ONE_FILE and len(keys) != 1:
                found = f": {', '.join(keys)}" if keys else ""
                raise NotLoaded(f"{entry.path} matched {len(keys)} files under {base}{found}")
            for i, key in enumerate(keys):
                dest = Path(tmp) / f"{n}-{i}"
                dest.mkdir()
                path = seqera.download(key, dest)
                if path is None:
                    raise NotLoaded(f"cannot download {key}")
                rows += read(entry, path, seqera, run_id)
    return rows
