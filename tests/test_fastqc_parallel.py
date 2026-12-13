import shutil
import subprocess
from pathlib import Path

import pytest

import fastqc_parallel
from conftest import REPO


@pytest.mark.parametrize(
    "name, report",
    [
        ("NA12878_R1.fastq.gz", "NA12878_R1_fastqc.html"),
        ("x_1.fq.gz", "x_1_fastqc.html"),
        ("plain.fastq", "plain_fastqc.html"),
    ],
)
def test_report_name(name, report):
    assert fastqc_parallel.report_name(Path(name)) == report


def init(tmp_path, argv):
    out = tmp_path / "out"
    argv("--output_folder", str(out), "--copy_logs_to_parent", "True")
    fastqc_parallel.init()
    return out


def test_failing_fastqc_fails_the_mini_batch(tmp_path, argv, fake_tools):
    fake_tools("fastqc", "echo 'Failed to process file' >&2; exit 2")
    out = init(tmp_path, argv)
    reads = tmp_path / "bad.fastq.gz"
    reads.write_bytes(b"not gzip")

    with pytest.raises(subprocess.CalledProcessError):
        fastqc_parallel.run([str(reads)])

    assert list(out.iterdir()) == []


def test_non_fastq_file_is_skipped(tmp_path, argv, fake_tools):
    fake_tools("fastqc", "exit 1")
    init(tmp_path, argv)
    notes = tmp_path / "notes.txt"
    notes.write_text("hello")

    assert fastqc_parallel.run([str(notes)]) == ["notes.txt\tskipped\tnot a FASTQ file"]
    assert not fake_tools.log.exists()  # fastqc was never called


@pytest.mark.skipif(not shutil.which("fastqc"), reason="needs fastqc (environments/fastqc/conda.yml)")
def test_reports_on_the_test_data_with_real_fastqc(tmp_path, argv):
    out = init(tmp_path, argv)
    reads = sorted((REPO / "test-data/reads").iterdir())

    rows = fastqc_parallel.run([str(p) for p in reads])

    assert [row.split("\t")[1] for row in rows] == ["ok"] * len(reads)
    for path in reads:
        report = out / fastqc_parallel.report_name(path)
        assert report.is_file()
        assert report.with_suffix(".zip").is_file()
