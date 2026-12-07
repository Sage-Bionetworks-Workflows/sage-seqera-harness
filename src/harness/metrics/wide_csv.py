"""A CSV of one row per sample, such as Cell Ranger ARC's summary.csv."""

import csv
from pathlib import Path

from harness.metrics.rows import Row


def wide_csv_rows(path: Path, sample_column: str, source: str) -> list[Row]:
    """(source, sample, metric, value) for every column but the sample column, in every row."""
    rows = []
    with path.open(newline="") as f:
        for rec in csv.DictReader(f):
            sample = rec.pop(sample_column)
            for metric, value in rec.items():
                rows.append((source, sample, metric, value))
    return rows
