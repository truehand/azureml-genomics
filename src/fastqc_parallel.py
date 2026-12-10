"""Azure ML parallel job entry script: run FastQC on FASTQ files.

Azure ML calls init() once in each worker process, then run(mini_batch) for
each mini-batch, where a mini-batch is a list of file paths from the input
folder. For each FASTQ file, FastQC writes <name>_fastqc.html and
<name>_fastqc.zip to the output folder. Files that are not FASTQ are skipped.

run() returns one row per input file. Azure ML appends these rows to the
step's manifest output, so it lists what happened to every file.
"""

from __future__ import annotations

import argparse
import logging
import re
import shlex
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger("fastqc")

FASTQ_SUFFIX = re.compile(r"\.f(?:ast)?q(?:\.gz)?$")

_output_dir: Path | None = None


def report_name(fastq: Path) -> str:
    """The name of the HTML report FastQC writes for a FASTQ file."""
    return FASTQ_SUFFIX.sub("", fastq.name) + "_fastqc.html"


def init() -> None:
    global _output_dir
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--output_folder", required=True)
    # Azure ML passes its own arguments too; ignore the ones that aren't ours.
    args, _ = parser.parse_known_args()
    _output_dir = Path(args.output_folder)
    _output_dir.mkdir(parents=True, exist_ok=True)
    log.info("Output folder: %s", _output_dir)


def run(mini_batch: list[str]) -> list[str]:
    if _output_dir is None:
        raise RuntimeError("init() has not been called")
    rows = []
    for item in mini_batch:
        path = Path(item)
        if not FASTQ_SUFFIX.search(path.name):
            log.info("Skipping %s: not a FASTQ file", path.name)
            rows.append(f"{path.name}\tskipped\tnot a FASTQ file")
            continue
        with tempfile.TemporaryDirectory(prefix="fastqc-") as scratch:
            command = ["fastqc", "--quiet", "--outdir", str(_output_dir), "--dir", scratch, str(path)]
            log.info("Running: %s", shlex.join(command))
            # check=True: a FastQC failure fails the mini-batch, so Azure ML retries it
            # and counts it against mini_batch_error_threshold.
            subprocess.run(command, check=True)
        rows.append(f"{path.name}\tok\t{report_name(path)}")
    return rows
