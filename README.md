# Genomics workflows on Azure Machine Learning

This repository shows how to run genomics workflows on Azure Machine Learning
(Azure ML). Each step runs in a versioned Docker environment, and each step is
a registered, versioned component. Files are processed in parallel across an
auto-scaling cluster, and every run records exactly which data, code and
software it used.

It accompanies the blog post
[Introducing Scalable and Enterprise-Grade Genomics Workflows in Azure ML](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/introducing-scalable-and-enterprise-grade-genomics-workflows-in-azure-ml/3752222)
(February 2023), which explains the approach.

> **Updated December 2026.** The sample was rewritten for the current Azure ML
> CLI and SDK v2. It now runs from a fresh clone, ships with test data, and
> fixes bugs in the 2023 code. See
> [What changed since the blog post](#what-changed-since-the-blog-post).

## What the pipeline does

```mermaid
flowchart LR
    reads[/"reads<br/>folder of FASTQ files"/]
    reference[/"reference<br/>genome FASTA"/]
    qc["seq_quality_control<br/>FastQC, parallel"]
    index["bwa_index<br/>BWA index"]
    align["bwa<br/>BWA-MEM + samtools, parallel"]
    qc_out[/"qc_reports"/]
    bam_out[/"alignments"/]
    reads --> qc --> qc_out
    reference --> index --> align
    reads --> align --> bam_out
```

| Step | Component | Environment | What it does |
|---|---|---|---|
| `seq_quality_control` | `fastqc:1` (parallel) | `fastqc:1` | Runs FastQC on every FASTQ file, several files per node at a time. |
| `bwa_index` | `bwa_index:1` (command) | `bwa:1` | Builds a BWA index of the reference genome. |
| `bwa` | `bwa_mem:1` (parallel) | `bwa:1` | Aligns every sample with BWA-MEM, then sorts and indexes with samtools. One sample per node at a time, using all its CPUs. |

`seq_quality_control` and `bwa_index` don't depend on each other, so they start
together. `bwa` starts once the index exists.

The alignment step pairs files by name: `<sample>_R1` with `<sample>_R2`,
`<sample>_R1_001` with `<sample>_R2_001` (Illumina), or `<sample>_1` with
`<sample>_2` (SRA/ENA), with `.fastq.gz`, `.fq.gz`, `.fastq` or `.fq` endings.
Any other FASTQ file is aligned as single-end reads.

Outputs:

- **qc_reports**: `<file>_fastqc.html` and `<file>_fastqc.zip` for every FASTQ file.
- **alignments**: for every sample, `<sample>.bam` (coordinate-sorted, with
  read group `ID`/`SM` set to the sample name), `<sample>.bam.bai`, and
  `<sample>.flagstat.txt`.
- Each parallel step also writes a **manifest** that lists every input file
  and what was done with it.

Each run writes to its own folder on the workspace's default datastore, so runs
never overwrite each other.

## Repository layout

```text
pipeline.yml          the pipeline: three steps wired together
components/           the three steps as versioned components
src/                  Python entry scripts for the two parallel steps
environments/         Docker build contexts: Dockerfile + pinned conda.yml + environment.yml
compute/              the compute cluster definition
data/                 data asset definitions: test data, hg38, your own reads
test-data/            tiny SARS-CoV-2 reads and genome (about 50 KB)
scripts/setup.sh      creates the cluster, environments, components and data assets
tests/                tests that run locally and in CI, no Azure needed
```

## Quick start

You need an Azure subscription in which you can create a resource group, or
an existing Azure ML workspace. The run below uses the test data and costs
little: the cluster uses low-priority nodes and scales to zero.

1. Install the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli)
   and its Azure ML extension, then sign in:

   ```bash
   az extension add --name ml --upgrade
   az login
   ```

2. Create the workspace (skip `--create-workspace` to use one you already
   have), then the cluster, environments, components and data assets:

   ```bash
   export AZURE_RESOURCE_GROUP=genomics-rg
   export AZURE_ML_WORKSPACE=genomics-ws
   export AZURE_LOCATION=westeurope
   scripts/setup.sh --create-workspace
   ```

3. Run the pipeline and open it in Azure ML studio:

   ```bash
   az ml job create --file pipeline.yml \
     --resource-group $AZURE_RESOURCE_GROUP --workspace-name $AZURE_ML_WORKSPACE --web
   ```

The first run takes longer: Azure ML builds the two Docker images then, and
reuses them afterwards.

Make sure your subscription has enough Azure ML vCPU quota in the region for
the cluster in `compute/genomics-cluster.yml` (Standard_E8ds_v5, 8 vCPUs per
node). To use another VM size, set `COMPUTE_SIZE` (and optionally
`COMPUTE_TIER`) when you run `setup.sh`.

## Running on your own data and hg38

1. Upload your FASTQ files to a folder in the workspace's default storage
   container, for example with [AzCopy](https://learn.microsoft.com/azure/storage/common/storage-use-azcopy-v10)
   or Azure Storage Explorer. Then register the folder as a data asset: edit the
   path in `data/reads-on-datastore.yml` and run

   ```bash
   az ml data create --file data/reads-on-datastore.yml \
     --resource-group $AZURE_RESOURCE_GROUP --workspace-name $AZURE_ML_WORKSPACE
   ```

2. Run the pipeline with these inputs instead of the test data. `setup.sh`
   already registered `hg38`, the UCSC hg38 analysis set: GRCh38 without
   alternate haplotypes, the usual choice for BWA.

   ```bash
   az ml job create --file pipeline.yml \
     --resource-group $AZURE_RESOURCE_GROUP --workspace-name $AZURE_ML_WORKSPACE \
     --set inputs.reads.path=azureml:genomics_reads:1 \
           inputs.reference.path=azureml:hg38:1 \
           inputs.index_prefix=hg38 \
           jobs.bwa.resources.instance_count=4
   ```

Indexing hg38 takes about an hour and 5 GB of memory. Azure ML reuses a step's
output when its inputs and component haven't changed, so later runs against
hg38 skip indexing.

## How versioning works

This is the main point of the blog post: every run can be reproduced and
audited.

- **Environments** (`environments/*/`): each one is a Dockerfile plus a
  `conda.yml` that pins every tool (bwa 0.7.19, samtools 1.25, FastQC 0.13.0)
  and a dated base image tag, so a rebuild gives the same software. To change
  one, edit it, bump `version` in its `environment.yml`, and point the
  components at the new version. Older versions stay registered and keep
  working.
- **Components** (`components/`): registering a component stores a snapshot
  of its code from `src/`, so `bwa_mem:1` always runs the same script. Change
  the code or environment, bump the version, and register again with
  `scripts/setup.sh`.
- **Data** (`data/`): data assets are versioned too. A run records exactly
  which version of each input it used.
- **Runs**: Azure ML studio shows, for every run, the component and
  environment versions, inputs, outputs, logs and who ran it.

While you're developing, you don't need to register a new component version
for every edit. Point a step at the component file instead, for example
`component: ./components/bwa_mem.yml`. Azure ML then registers it anonymously
at each submit. The CI workflow does this to test each commit.

To share environments and components between workspaces, teams or regions,
publish them to an
[Azure ML registry](https://learn.microsoft.com/azure/machine-learning/how-to-share-models-pipelines-across-workspaces-with-registries)
with `az ml environment create --registry-name ...` and
`az ml component create --registry-name ...`.

## Tuning the parallel steps

Both parallel steps use `mini_batch_size: "1"`: each mini-batch is one file.
In the alignment step a read 2 file has nothing left to do, because its sample
was aligned with its read 1 file. These settings can be overridden for a run,
in `pipeline.yml` or with `--set jobs.<step>.<setting>=<value>`:

| Setting | Default (`fastqc` / `bwa_mem`) | Meaning |
|---|---|---|
| `resources.instance_count` | 1 / 2 | Nodes for the step. |
| `max_concurrency_per_instance` | 4 / 1 | Files processed at once on each node. |
| `inputs.threads` (`bwa_mem` only) | 0 | Threads for bwa and samtools; 0 means all CPUs of the node. Lower it if you raise `max_concurrency_per_instance`. |
| `retry_settings.max_retries` | 2 / 2 | Retries for a failed or timed-out file, for example after a low-priority node was pre-empted. |
| `retry_settings.timeout` | 3600 / 21600 | Seconds allowed for one file or sample. |
| `mini_batch_error_threshold` | 0 / 0 | Failed files the step tolerates. 0 fails the step if any file still fails after its retries; -1 ignores all failures. |

The entry scripts check every tool's exit code, so a failed tool fails its
mini-batch, and Azure ML retries it. Logs are under **Outputs + logs →
logs/user** for each step in studio.

## Testing locally

The tests need no Azure subscription. They check the file pairing and error
handling, run each entry script end to end on the test data with the real
tools, and validate every YAML file with the Azure ML SDK.

```bash
# Alignment tests in the same pinned environment the Docker image uses
conda env create --prefix ./.env-bwa --file environments/bwa/conda.yml
conda run --prefix ./.env-bwa pip install pytest pyyaml
conda run --prefix ./.env-bwa pytest

# YAML validation with the Azure ML SDK v2
pip install azure-ai-ml pytest pyyaml
pytest tests/test_azureml_yaml.py
```

Use `environments/fastqc/conda.yml` the same way for the FastQC test. Tests
whose tools aren't installed are skipped.

## Continuous integration

`.github/workflows/ci.yml` runs the tests in both environments and validates
the YAML on every push and pull request. Run it by hand with **run_on_azure**
ticked, and it also runs the pipeline on the test data in your workspace. That
needs an Entra ID app with a federated credential for the repository (no
stored passwords), and the secrets and variables listed in the workflow file.

## Costs and clean-up

The cluster scales to zero nodes when idle and uses low-priority VMs.
Low-priority nodes can be pre-empted; Azure ML then retries the affected
files. The workspace itself has small standing costs for its storage account,
key vault, Application Insights and container registry. To delete everything
the quick start created:

```bash
az group delete --name $AZURE_RESOURCE_GROUP
```

## What changed since the blog post

The blog post's approach still holds. These are the changes in this
repository since February 2023:

| In 2023 | Now |
|---|---|
| The alignment script crashed on every paired file: it joined the number of threads into a string without converting it. | Fixed, and covered by a test that aligns the test data with the real tools. |
| Tool failures were reported as successes, so retries never happened. | Every exit code is checked, and partial outputs are removed. |
| Files without `_R1`/`_R2` names were aligned against themselves as both mates. | They are aligned as single-end reads; `_1`/`_2` and Illumina `_R1_001` names are paired too. |
| Uncompressed SAM output, no read groups; the full index was copied for every file. | Sorted, indexed BAM with read groups and a flagstat report; each node downloads the index once. |
| Tools installed with `apt-get` at whatever version Ubuntu had, plus Python 3.8 and the v1 Azure ML SDK. | Tools pinned from bioconda, Python 3.11, a dated base image tag. Only the two v1 packages that Azure ML's parallel runtime uses are kept. |
| Only the indexer was a registered component, and versions didn't match between files. | All three steps are registered components; a test checks that every version reference exists. |
| Subscription IDs and fixed output folders in `pipeline.yml`; the cluster and data were set up by clicking in the portal. | Short `azureml://datastores/...` paths, per-run outputs, and YAML plus `setup.sh` for everything. |
| Multi-GB input files that only the author had. | Test data in the repository; hg38 is the analysis set. |
| Standard_D13_v2 nodes. | Standard_E8ds_v5: the Dv2 series retires on 1 May 2028. |

Some statements in the blog post now map to different Azure ML features:

- **Azure ML SDK and CLI v1** are retired: CLI v1 support ended on
  30 September 2025 and SDK v1 support on 30 June 2026. Everything here uses
  the v2 CLI (`az ml`) and YAML.
- **Publishing pipelines and calling them from other services**: v1 published
  pipelines are replaced by
  [schedules](https://learn.microsoft.com/azure/machine-learning/how-to-schedule-pipeline-job)
  (`az ml schedule create`) and by deploying a pipeline component to a
  [batch endpoint](https://learn.microsoft.com/azure/machine-learning/how-to-use-batch-pipeline-deployments),
  which other services can call over REST.
- **Running pipelines on your laptop**: the entry scripts and environments are
  tested locally, as described in [Testing locally](#testing-locally).
  Parallel steps themselves run in Azure ML.

## Contributing

Contributions are welcome, especially more reusable components and
environments for genomics tools, for example variant calling or MultiQC
reports. Open an issue or a pull request.
