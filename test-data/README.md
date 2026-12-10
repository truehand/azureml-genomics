# Test data

Tiny files that let the whole pipeline run in minutes for a few cents. The
alignments mean nothing biologically; they only show that every step works.

| File | Source in [nf-core/test-datasets](https://github.com/nf-core/test-datasets/tree/modules/data/genomics/sarscov2) (branch `modules`) |
|---|---|
| `reference/sarscov2.fa.gz` | `genome/genome.fasta.gz`: SARS-CoV-2 isolate MT192765.1 |
| `reads/sample1_R1.fastq.gz`, `reads/sample1_R2.fastq.gz` | `illumina/fastq/test_1.fastq.gz`, `test_2.fastq.gz`: 100 read pairs from ERR5069949 |
| `reads/sample2_1.fastq.gz`, `reads/sample2_2.fastq.gz` | `illumina/fastq/test2_1.fastq.gz`, `test2_2.fastq.gz`: the same 100 read pairs |

The two samples are identical on purpose: they cover both file-naming
conventions the alignment step understands (`_R1`/`_R2` and `_1`/`_2`).

nf-core/test-datasets is released under the MIT licence, Copyright (c) 2018 nf-core.
