"""nf-sra2fastq's manifest of the FASTQs it published."""

import csv
from pathlib import Path

from harness.metrics.rows import Row


def manifest_rows(path: Path, source: str) -> list[Row]:
    """The read length and size of each FASTQ, by SRA run."""
    rows = []
    with path.open(newline="") as f:
        for rec in csv.DictReader(f):
            read = f"read{rec['Read']}" if rec["Read"] else "read"
            rows.append((source, rec["Run"], f"{read}_mean_length", rec["ReadLength"]))
            rows.append((source, rec["Run"], f"{read}_size_bytes", rec["Size"]))
    return rows
