"""Azure ML parallel job entry script: align FASTQ files with BWA-MEM.

Azure ML calls init() once in each worker process, then run(mini_batch) for
each mini-batch, where a mini-batch is a list of file paths from the input
folder.

For every sample the script writes, to the output folder:
  <sample>.bam               coordinate-sorted alignments with a read group
  <sample>.bam.bai           BAM index
  <sample>.flagstat.txt      samtools flagstat summary

Paired-end files are recognised by the usual naming conventions:
  <sample>_R1.fastq.gz + <sample>_R2.fastq.gz
  <sample>_R1_001.fastq.gz + <sample>_R2_001.fastq.gz   (Illumina)
  <sample>_1.fastq.gz + <sample>_2.fastq.gz             (SRA/ENA)
(.fq, .fq.gz and uncompressed .fastq work too). A read 1 file is aligned
together with its read 2 mate, and the read 2 file is skipped when its own
turn comes. A FASTQ file without mate naming is aligned as single-end reads.
Files that are not FASTQ are skipped.

run() returns one row per input file. Azure ML appends these rows to the
step's manifest output, so it lists what happened to every file.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import shlex
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("bwa_mem")

FASTQ_SUFFIX = re.compile(r"\.f(?:ast)?q(?:\.gz)?$")
MATE_NAME = re.compile(
    r"^(?P<sample>.+)_(?P<r>R?)(?P<mate>[12])(?P<suffix>(?:_\d{3})?\.f(?:ast)?q(?:\.gz)?)$"
)


@dataclass(frozen=True)
class Sample:
    """A sample to align: one FASTQ file (single-end) or two (paired-end)."""

    name: str
    reads: tuple[Path, ...]


@dataclass(frozen=True)
class Settings:
    index_prefix: str
    output_dir: Path
    threads: int


_settings: Settings | None = None


def sample_for(path: Path) -> Sample | None:
    """Return the sample a FASTQ file starts, or None if there is nothing to do for it.

    Read 2 files return None, because they are aligned with their read 1 file.
    Raises FileNotFoundError when a read 1 file has no read 2 mate.
    """
    if not FASTQ_SUFFIX.search(path.name):
        return None
    match = MATE_NAME.match(path.name)
    if match is None:
        return Sample(FASTQ_SUFFIX.sub("", path.name), (path,))
    if match["mate"] == "2":
        return None
    mate = path.with_name(f"{match['sample']}_{match['r']}2{match['suffix']}")
    if not mate.is_file():
        raise FileNotFoundError(f"{path.name} has no mate: expected {mate.name} next to it")
    return Sample(match["sample"], (path, mate))


def find_index_prefix(index_dir: Path) -> str:
    """Return the BWA index prefix inside index_dir (the path of its .bwt file, minus .bwt)."""
    bwt_files = sorted(index_dir.glob("*.bwt"))
    if len(bwt_files) != 1:
        raise ValueError(f"expected one BWA index (*.bwt) in {index_dir}, found {len(bwt_files)}")
    return str(bwt_files[0].with_suffix(""))


def run_checked(*commands: list[str]) -> None:
    """Run one command, or several joined by pipes, and raise if any of them fails.

    stderr is not captured: it goes to the worker's log, where Azure ML keeps it.
    """
    log.info("Running: %s", " | ".join(shlex.join(c) for c in commands))
    processes: list[subprocess.Popen] = []
    try:
        upstream = None
        for i, command in enumerate(commands):
            is_last = i == len(commands) - 1
            process = subprocess.Popen(
                command, stdin=upstream, stdout=None if is_last else subprocess.PIPE
            )
            if upstream is not None:
                upstream.close()  # so the producer gets SIGPIPE if this consumer exits early
            upstream = process.stdout
            processes.append(process)
    except BaseException:  # e.g. a tool that isn't installed: stop the ones already started
        for process in processes:
            process.kill()
            process.wait()
        raise
    for command, process in zip(commands, processes):
        if process.wait() != 0:
            raise subprocess.CalledProcessError(process.returncode, command)


def align(sample: Sample, settings: Settings) -> Path:
    """Align one sample to a sorted, indexed BAM and write its flagstat report."""
    bam = settings.output_dir / f"{sample.name}.bam"
    flagstat = settings.output_dir / f"{sample.name}.flagstat.txt"
    outputs = [bam, Path(f"{bam}.bai"), flagstat]
    threads = str(settings.threads)
    read_group = f"@RG\\tID:{sample.name}\\tSM:{sample.name}\\tPL:ILLUMINA"
    try:
        with tempfile.TemporaryDirectory(prefix=f"{sample.name}-sort-") as sort_dir:
            run_checked(
                ["bwa", "mem", "-t", threads, "-R", read_group, settings.index_prefix,
                 *map(str, sample.reads)],
                ["samtools", "sort", "-@", threads, "-T", f"{sort_dir}/part", "-o", str(bam), "-"],
            )
        run_checked(["samtools", "index", str(bam)])
        with open(flagstat, "w") as report:
            log.info("Running: samtools flagstat %s", bam)
            subprocess.run(["samtools", "flagstat", str(bam)], stdout=report, check=True)
    except BaseException:
        for path in outputs:  # don't leave partial results behind for a retry to trip over
            path.unlink(missing_ok=True)
        raise
    return bam


def init() -> None:
    global _settings
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--index", required=True, help="folder holding one BWA index")
    parser.add_argument("--output_folder", required=True)
    parser.add_argument("--threads", type=int, default=0, help="0 means all CPUs of the node")
    # Azure ML passes its own arguments too; ignore the ones that aren't ours.
    args, _ = parser.parse_known_args()

    output_dir = Path(args.output_folder)
    output_dir.mkdir(parents=True, exist_ok=True)
    _settings = Settings(
        index_prefix=find_index_prefix(Path(args.index)),
        output_dir=output_dir,
        threads=args.threads or os.cpu_count() or 1,
    )
    log.info("Settings: %s", _settings)


def run(mini_batch: list[str]) -> list[str]:
    if _settings is None:
        raise RuntimeError("init() has not been called")
    rows = []
    for item in mini_batch:
        path = Path(item)
        sample = sample_for(path)
        if sample is None:
            reason = "read 2, aligned with read 1" if FASTQ_SUFFIX.search(path.name) else "not a FASTQ file"
            log.info("Skipping %s: %s", path.name, reason)
            rows.append(f"{path.name}\tskipped\t{reason}")
            continue
        log.info("Aligning sample %s: %s", sample.name, ", ".join(p.name for p in sample.reads))
        bam = align(sample, _settings)
        rows.append(f"{path.name}\taligned\t{bam.name}")
    return rows
