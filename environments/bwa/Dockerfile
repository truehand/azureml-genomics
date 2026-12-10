# Azure ML environment "bwa": BWA and samtools, pinned in conda.yml.
#
# The base image is Azure ML's maintained Ubuntu 24.04 image. Its date tag is
# pinned so that a rebuild starts from the same OS layer; move it forward on
# purpose (and bump the environment version) when you want OS updates.
# Available tags: https://mcr.microsoft.com/v2/azureml/openmpi5.0-ubuntu24.04/tags/list
FROM mcr.microsoft.com/azureml/openmpi5.0-ubuntu24.04:20261209.v2

# micromamba is a single static binary that installs conda packages. Using it,
# rather than the image's own conda, keeps the build independent of Anaconda's
# default channels and their terms of service.
ARG MICROMAMBA_VERSION=2.10.0-0
ARG MICROMAMBA_SHA256=701f39c06f8e6a670a0e186c8479b9e5c0502a2f0cda6cef65d83bdd2875e8bd
ADD https://github.com/mamba-org/micromamba-releases/releases/download/${MICROMAMBA_VERSION}/micromamba-linux-64 /usr/local/bin/micromamba
RUN echo "${MICROMAMBA_SHA256}  /usr/local/bin/micromamba" | sha256sum --check - \
    && chmod 755 /usr/local/bin/micromamba

# Azure ML's own images use this variable to name the job's Python environment.
ENV AZUREML_CONDA_ENVIRONMENT_PATH=/azureml-envs/bwa
ENV MAMBA_ROOT_PREFIX=/opt/micromamba

COPY conda.yml /tmp/conda.yml
RUN micromamba create --yes --prefix "$AZUREML_CONDA_ENVIRONMENT_PATH" --file /tmp/conda.yml \
    && micromamba clean --all --yes \
    && rm /tmp/conda.yml

# Put the environment first on PATH so jobs use its python, bwa and samtools.
ENV PATH=$AZUREML_CONDA_ENVIRONMENT_PATH/bin:$PATH

# Fail the build early if a tool is missing.
RUN bwa 2>&1 | grep -q "^Version: " && samtools --version
