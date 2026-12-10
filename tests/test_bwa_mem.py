import gzip
import shutil
import subprocess
from pathlib import Path

import pytest

import bwa_mem
from conftest import REPO

# Fake samtools: `sort -o FILE` and `index FILE` create their output files.
FAKE_SAMTOOLS = """
case "$1" in
  sort) while [ $# -gt 0 ]; do [ "$1" = "-o" ] && touch "$2"; shift; done; cat > /dev/null ;;
  index) touch "$2.bai" ;;
  flagstat) echo "0 + 0 in total" ;;
esac
"""


def touch(folder: Path, *names: str) -> list[Path]:
    paths = [folder / name for name in names]
    for path in paths:
        path.write_bytes(b"")
    return paths


@pytest.mark.parametrize(
    "read1, read2, sample",
    [
        ("NA12878_R1.fastq.gz", "NA12878_R2.fastq.gz", "NA12878"),
        ("S1_L001_R1_001.fastq.gz", "S1_L001_R2_001.fastq.gz", "S1_L001"),
        ("SRR123_1.fastq.gz", "SRR123_2.fastq.gz", "SRR123"),
        ("x_R1.fq", "x_R2.fq", "x"),
    ],
)
def test_read1_is_paired_with_its_mate(tmp_path, read1, read2, sample):
    r1, r2 = touch(tmp_path, read1, read2)
    assert bwa_mem.sample_for(r1) == bwa_mem.Sample(sample, (r1, r2))
    assert bwa_mem.sample_for(r2) is None


def test_file_without_mate_naming_is_single_end(tmp_path):
    (reads,) = touch(tmp_path, "sample_12.fastq.gz")
    assert bwa_mem.sample_for(reads) == bwa_mem.Sample("sample_12", (reads,))


def test_read1_without_mate_is_an_error(tmp_path):
    (r1,) = touch(tmp_path, "NA12878_R1.fastq.gz")
    with pytest.raises(FileNotFoundError, match="NA12878_R2.fastq.gz"):
        bwa_mem.sample_for(r1)


def test_non_fastq_file_is_skipped(tmp_path):
    (readme,) = touch(tmp_path, "README.md")
    assert bwa_mem.sample_for(readme) is None


def test_index_prefix_is_found_from_the_bwt_file(tmp_path):
    touch(tmp_path, "hg38.amb", "hg38.ann", "hg38.bwt", "hg38.pac", "hg38.sa")
    assert bwa_mem.find_index_prefix(tmp_path) == str(tmp_path / "hg38")


@pytest.mark.parametrize("files", [(), ("a.bwt", "b.bwt")])
def test_index_folder_must_hold_exactly_one_index(tmp_path, files):
    touch(tmp_path, *files)
    with pytest.raises(ValueError, match="expected one BWA index"):
        bwa_mem.find_index_prefix(tmp_path)


def init_with_fake_index(tmp_path, argv, *extra):
    index = tmp_path / "index"
    index.mkdir()
    touch(index, "ref.bwt")
    out = tmp_path / "out"
    # Azure ML adds its own arguments; init() must ignore them.
    argv("--index", str(index), "--output_folder", str(out), *extra,
         "--copy_logs_to_parent", "True", "--first_task_creation_timeout", "1800")
    bwa_mem.init()
    return index, out


def test_run_reports_every_file_and_passes_read_group(tmp_path, argv, fake_tools):
    fake_tools("bwa", "exit 0")
    fake_tools("samtools", FAKE_SAMTOOLS)
    reads = tmp_path / "reads"
    reads.mkdir()
    r1, r2, notes = touch(reads, "s1_R1.fastq.gz", "s1_R2.fastq.gz", "notes.txt")
    index, out = init_with_fake_index(tmp_path, argv, "--threads", "3")

    rows = bwa_mem.run([str(r1), str(r2), str(notes)])

    assert rows == [
        "s1_R1.fastq.gz\taligned\ts1.bam",
        "s1_R2.fastq.gz\tskipped\tread 2, aligned with read 1",
        "notes.txt\tskipped\tnot a FASTQ file",
    ]
    assert sorted(p.name for p in out.iterdir()) == ["s1.bam", "s1.bam.bai", "s1.flagstat.txt"]
    bwa_call = next(line for line in fake_tools.log.read_text().splitlines() if line.startswith("bwa "))
    assert bwa_call == f"bwa mem -t 3 -R @RG\\tID:s1\\tSM:s1\\tPL:ILLUMINA {index}/ref {r1} {r2}"


def test_failing_aligner_fails_the_mini_batch_and_leaves_no_partial_output(tmp_path, argv, fake_tools):
    fake_tools("bwa", "echo 'index file not found' >&2; exit 1")
    fake_tools("samtools", FAKE_SAMTOOLS)
    reads = tmp_path / "reads"
    reads.mkdir()
    (single,) = touch(reads, "s2.fastq.gz")
    _, out = init_with_fake_index(tmp_path, argv)

    with pytest.raises(subprocess.CalledProcessError) as failure:
        bwa_mem.run([str(single)])

    assert failure.value.cmd[:2] == ["bwa", "mem"]
    assert list(out.iterdir()) == []


def test_threads_default_to_all_cpus(tmp_path, argv, monkeypatch):
    monkeypatch.setattr(bwa_mem.os, "cpu_count", lambda: 16)
    init_with_fake_index(tmp_path, argv)
    assert bwa_mem._settings.threads == 16


@pytest.mark.skipif(
    not (shutil.which("bwa") and shutil.which("samtools")),
    reason="needs bwa and samtools (environments/bwa/conda.yml)",
)
def test_aligns_the_test_data_with_real_tools(tmp_path, argv):
    index = tmp_path / "index"
    index.mkdir()
    subprocess.run(
        ["bwa", "index", "-p", str(index / "sarscov2"), str(REPO / "test-data/reference/sarscov2.fa.gz")],
        check=True, capture_output=True,
    )
    out = tmp_path / "out"
    argv("--index", str(index), "--output_folder", str(out), "--threads", "2")
    bwa_mem.init()

    reads = sorted((REPO / "test-data/reads").iterdir())
    rows = [row for path in reads for row in bwa_mem.run([str(path)])]

    assert [row.split("\t")[1] for row in rows] == ["aligned", "skipped", "aligned", "skipped"]
    for sample in ("sample1", "sample2"):
        bam = out / f"{sample}.bam"
        assert Path(f"{bam}.bai").is_file()
        header = subprocess.run(["samtools", "view", "-H", str(bam)], check=True,
                                capture_output=True, text=True).stdout
        assert f"@RG\tID:{sample}\tSM:{sample}" in header
        assert "SO:coordinate" in header
        flagstat = (out / f"{sample}.flagstat.txt").read_text().splitlines()
        counts = {line.split(" + 0 ")[1].split(" (")[0]: int(line.split()[0]) for line in flagstat}
        assert counts["primary"] == 200, flagstat  # 100 read pairs
        assert counts["primary mapped"] > 150, flagstat
        assert counts["properly paired"] > 150, flagstat
