"""Checks on the Azure ML YAML files that need no Azure subscription.

The cross-reference tests catch version drift, for example a component
pointing at an environment version that environments/ doesn't define. The
load tests run the files through the Azure ML SDK v2's own schema validation,
which is what `az ml ... create` uses.
"""

from pathlib import Path

import pytest

from conftest import REPO

yaml = pytest.importorskip("yaml")


def read(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def asset_ids(folder: str, pattern: str) -> set[str]:
    return {f"azureml:{d['name']}:{d['version']}" for d in map(read, REPO.glob(f"{folder}/{pattern}"))}


ENVIRONMENTS = asset_ids("environments", "*/environment.yml")
COMPONENTS = asset_ids("components", "*.yml")
DATA = asset_ids("data", "*.yml")
COMPUTE = {f"azureml:{read(p)['name']}" for p in REPO.glob("compute/*.yml")}


@pytest.mark.parametrize("path", sorted(REPO.glob("components/*.yml")), ids=lambda p: p.name)
def test_component_uses_a_defined_environment(path):
    component = read(path)
    environment = component.get("environment") or component["task"]["environment"]
    assert environment in ENVIRONMENTS


def test_pipeline_uses_defined_components_data_and_compute():
    pipeline = read(REPO / "pipeline.yml")
    for job in pipeline["jobs"].values():
        assert job["component"] in COMPONENTS
    for value in pipeline["inputs"].values():
        if isinstance(value, dict):
            assert value["path"] in DATA
    assert pipeline["settings"]["default_compute"] in COMPUTE


def test_environment_build_context_has_a_dockerfile_and_conda_spec():
    for path in REPO.glob("environments/*/environment.yml"):
        assert (path.parent / "Dockerfile").is_file()
        assert (path.parent / "conda.yml").is_file()


@pytest.fixture(scope="module")
def ml():
    return pytest.importorskip("azure.ai.ml", reason="needs azure-ai-ml (pip install azure-ai-ml)")


@pytest.mark.parametrize("path", sorted(REPO.glob("components/*.yml")), ids=lambda p: p.name)
def test_component_loads(ml, path):
    component = ml.load_component(source=path)
    assert component.version == "1"


def test_pipeline_loads(ml):
    pipeline = ml.load_job(source=REPO / "pipeline.yml")
    assert set(pipeline.jobs) == {"seq_quality_control", "bwa_index", "bwa"}


def test_pipeline_inputs_can_be_overridden_for_hg38(ml):
    # The same overrides the README gives for `az ml job create --set ...`.
    pipeline = ml.load_job(
        source=REPO / "pipeline.yml",
        params_override=[
            {"inputs.reads.path": "azureml:genomics_reads:1"},
            {"inputs.reference.path": "azureml:hg38:1"},
            {"inputs.index_prefix": "hg38"},
        ],
    )
    inputs = pipeline._to_dict()["inputs"]
    assert inputs["reads"]["path"] == "azureml:genomics_reads:1"
    assert inputs["reference"]["path"] == "azureml:hg38:1"
    assert inputs["index_prefix"] == "hg38"


@pytest.mark.parametrize("path", sorted(REPO.glob("environments/*/environment.yml")), ids=lambda p: p.parent.name)
def test_environment_loads(ml, path):
    assert ml.load_environment(source=path).build is not None


@pytest.mark.parametrize("path", sorted(REPO.glob("data/*.yml")), ids=lambda p: p.name)
def test_data_asset_loads(ml, path):
    ml.load_data(source=path)


def test_compute_loads(ml):
    compute = ml.load_compute(source=REPO / "compute/genomics-cluster.yml")
    assert compute.min_instances == 0
