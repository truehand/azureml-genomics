#!/usr/bin/env bash
# Creates everything pipeline.yml needs in an Azure ML workspace: the compute
# cluster, the two environments, the three components and the data assets.
#
# Safe to re-run: an asset whose name and version already exist is left as it
# is. Asset versions are immutable, so to publish a change, bump `version` in
# its YAML file (and in whatever refers to it).
#
# Usage:
#   export AZURE_RESOURCE_GROUP=genomics-rg
#   export AZURE_ML_WORKSPACE=genomics-ws
#   scripts/setup.sh
#
# To create the resource group and workspace as well:
#   export AZURE_LOCATION=westeurope
#   scripts/setup.sh --create-workspace
#
# If your subscription has no quota for the cluster in
# compute/genomics-cluster.yml, override its VM size, tier or node count
# (only used when the cluster is created), for example:
#   COMPUTE_SIZE=Standard_E4ads_v5 COMPUTE_TIER=dedicated scripts/setup.sh
set -euo pipefail

cd "$(dirname "$0")/.."

: "${AZURE_RESOURCE_GROUP:?Set AZURE_RESOURCE_GROUP}"
: "${AZURE_ML_WORKSPACE:?Set AZURE_ML_WORKSPACE}"
workspace=(--resource-group "$AZURE_RESOURCE_GROUP" --workspace-name "$AZURE_ML_WORKSPACE")

if [[ "${1:-}" == "--create-workspace" ]]; then
  : "${AZURE_LOCATION:?Set AZURE_LOCATION to create a workspace}"
  echo "creating resource group $AZURE_RESOURCE_GROUP and workspace $AZURE_ML_WORKSPACE in $AZURE_LOCATION"
  az group create --name "$AZURE_RESOURCE_GROUP" --location "$AZURE_LOCATION" --output none
  az ml workspace create --name "$AZURE_ML_WORKSPACE" --resource-group "$AZURE_RESOURCE_GROUP" \
    --location "$AZURE_LOCATION" --output none
elif [[ $# -gt 0 ]]; then
  echo "unknown option: $1" >&2
  exit 2
fi

# The value of a top-level key in one of our (simple) YAML files.
yaml_value() { sed -n "s/^$1: *//p" "$2" | head -n 1; }

# ensure <compute|environment|component|data> <yaml file> [create options...]
ensure() {
  local kind=$1 file=$2
  shift 2
  local name version label
  name=$(yaml_value name "$file")
  version=$(yaml_value version "$file")
  label="$kind $name${version:+:$version}"
  local id=(--name "$name")
  [[ -n "$version" ]] && id+=(--version "$version")

  if az ml "$kind" show "${id[@]}" "${workspace[@]}" --output none 2>/dev/null; then
    echo "exists:   $label"
  else
    echo "creating: $label"
    az ml "$kind" create --file "$file" "${workspace[@]}" --output none "$@"
  fi
}

compute_overrides=()
[[ -n "${COMPUTE_SIZE:-}" ]] && compute_overrides+=("size=$COMPUTE_SIZE")
[[ -n "${COMPUTE_TIER:-}" ]] && compute_overrides+=("tier=$COMPUTE_TIER")
[[ -n "${COMPUTE_MAX_INSTANCES:-}" ]] && compute_overrides+=("max_instances=$COMPUTE_MAX_INSTANCES")
ensure compute compute/genomics-cluster.yml ${compute_overrides[@]+--set "${compute_overrides[@]}"}
# Environments first: components refer to them. Azure ML builds each image the
# first time a job uses it, so the first run takes longer than later ones.
for file in environments/*/environment.yml; do ensure environment "$file"; done
for file in components/*.yml; do ensure component "$file"; done
for file in data/test-reads.yml data/test-reference.yml data/hg38.yml; do ensure data "$file"; done

cat <<EOF

Done. Run the pipeline on the test data with:
  az ml job create --file pipeline.yml --resource-group $AZURE_RESOURCE_GROUP --workspace-name $AZURE_ML_WORKSPACE --web
EOF
