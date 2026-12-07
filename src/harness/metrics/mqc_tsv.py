"""MultiQC custom-content tables, `*_mqc.tsv`."""

import csv
from pathlib import Path

from harness.metrics.rows import Row


def mqc_tsv_rows(path: Path, source: str) -> list[Row]:
    """(source, sample, metric, value) from a MultiQC custom-content table: '#' header lines, then a
    tab-separated table whose first column is the sample."""
    lines = [line for line in path.read_text().splitlines() if line and not line.startswith("#")]
    reader = csv.reader(lines, delimiter="\t")
    header = next(reader)
    rows = []
    for row in reader:
        for metric, value in zip(header[1:], row[1:]):
            rows.append((source, row[0], metric, value))
    return rows
