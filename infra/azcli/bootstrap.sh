#!/usr/bin/env bash
set -euo pipefail

RG=${RG:-rg-billing-archiver}
LOC=${LOC:-eastus}
SUB=${SUB:-""}

if [[ -n "$SUB" ]]; then
  az account set --subscription "$SUB"
fi

az group create -n "$RG" -l "$LOC"

# Bicep deploy
az deployment group create \
  -g "$RG" \
  -f infra/bicep/main.bicep \
  -p location="$LOC" envName="prod"