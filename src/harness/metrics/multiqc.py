"""MultiQC's general statistics, and the FastQC renaming nf-core/scrnaseq needs."""

import json
import re
from pathlib import Path

from harness.metrics.rows import Row


def multiqc_rows(path: Path) -> list[Row]:
    """(source, sample, metric, value) from MultiQC's general statistics, in either JSON layout:
    a list of {sample: {metric: value}} with a parallel list of headers (MultiQC 1.13 and earlier),
    or {module: {sample: {metric: value}}} with headers keyed the same way (later versions).

    The source is the section's namespace, which tells apart blocks that share sample and metric
    names, such as nf-core/atacseq's filtered and unfiltered SAMtools stats. Headers cover only the
    columns MultiQC displays, so the namespace is taken from any header in the block."""
    data = json.loads(path.read_text())
    stats = data.get("report_general_stats_data") or []
    headers = data.get("report_general_stats_headers") or []
    if isinstance(stats, list):
        blocks = [(block, header, "") for block, header in zip(stats, headers)]
    else:
        blocks = [(block, headers.get(module) or {}, module) for module, block in stats.items()]
    rows = []
    for block, header, fallback in blocks:
        source = next((h["namespace"] for h in header.values() if h.get("namespace")), fallback)
        for sample, metrics in block.items():
            for metric, value in metrics.items():
                rows.append((source, sample, metric, value))
    return rows


def fastqc_inputs(tasks: list[dict]) -> dict[str, str]:
    """The FASTQ behind each name FastQC reported, from the run's FASTQC task scripts. The module
    links each FASTQ to <sample>_<n>.gz with `printf "%s %s\\n" <staged FASTQ> <link> ...` before
    running FastQC, and MultiQC names the sample after the link."""
    names = {}
    for task in tasks:
        if task["process"].split(":")[-1] != "FASTQC" or not task.get("script"):
            continue
        links = re.search(r'printf "%s %s\\n" (.*?) \|', task["script"])
        if not links:
            continue
        words = links.group(1).split()
        for fastq, link in zip(words[0::2], words[1::2]):
            names[link.removesuffix(".gz")] = re.sub(r"\.f(ast)?q\.gz$", "", Path(fastq).name)
    return names


def rename_fastqc(rows: list[Row], names: dict[str, str]) -> list[Row]:
    return [(source, names.get(sample, sample), metric, value) for source, sample, metric, value in rows]
