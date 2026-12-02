#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# K-Base — Azure deployment script
#
# Usage:
#   chmod +x infra/deploy.sh
#   ./infra/deploy.sh <resource-group> [environment]
#
# Prerequisites:
#   az login
#   az account set --subscription <sub-id>
# ---------------------------------------------------------------------------
set -euo pipefail

RESOURCE_GROUP="${1:?Usage: $0 <resource-group> [dev|staging|prod]}"
ENVIRONMENT="${2:-dev}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(dirname "$SCRIPT_DIR")"

echo "==> Deploying K-Base ($ENVIRONMENT) to resource group: $RESOURCE_GROUP"

# ── 1a. Deploy infrastructure only (ACR + Postgres + Container Apps env) ─────
#        Skip Container Apps so images can be pushed before they're referenced.
echo "==> Step 1a: Deploying infrastructure (no Container Apps)..."
az deployment group create \
  --resource-group "$RESOURCE_GROUP" \
  --template-file "$SCRIPT_DIR/main.bicep" \
  --parameters "$SCRIPT_DIR/parameters.bicepparam" \
  --parameters deployApps=false \
  --output none

# Read deployment outputs via az --query (no jq dependency). Default deployment
# name matches the template file basename, i.e. "main".
ACR_SERVER=$(az deployment group show -g "$RESOURCE_GROUP" -n main --query 'properties.outputs.containerRegistryLoginServer.value' -o tsv)
BACKEND_URL=$(az deployment group show -g "$RESOURCE_GROUP" -n main --query 'properties.outputs.backendUrl.value' -o tsv)
FRONTEND_URL=$(az deployment group show -g "$RESOURCE_GROUP" -n main --query 'properties.outputs.frontendUrl.value' -o tsv)

echo "    ACR: $ACR_SERVER"
echo "    Backend URL: $BACKEND_URL"
echo "    Frontend URL: $FRONTEND_URL"

# ── 2. Authenticate Docker to ACR ────────────────────────────────────────────
echo "==> Step 2: Logging in to ACR..."
az acr login --name "${ACR_SERVER%%.*}"

# ── 3. Build & push backend image ────────────────────────────────────────────
echo "==> Step 3: Building & pushing backend image..."
docker build \
  -t "$ACR_SERVER/pike-backend:latest" \
  "$ROOT_DIR/backend"
docker push "$ACR_SERVER/pike-backend:latest"

# ── 4. Build & push frontend image (bake in backend URL) ─────────────────────
echo "==> Step 4: Building & pushing frontend image..."
docker build \
  --build-arg "VITE_API_BASE_URL=$BACKEND_URL/api/v1" \
  -t "$ACR_SERVER/pike-frontend:latest" \
  "$ROOT_DIR/frontend"
docker push "$ACR_SERVER/pike-frontend:latest"

# ── 1b. Deploy Container Apps now that images exist in ACR ───────────────────
echo "==> Step 1b: Deploying Container Apps..."
az deployment group create \
  --resource-group "$RESOURCE_GROUP" \
  --template-file "$SCRIPT_DIR/main.bicep" \
  --parameters "$SCRIPT_DIR/parameters.bicepparam" \
  --parameters deployApps=true \
  --output none

# ── 5. Restart container app revisions to pull new images ────────────────────
echo "==> Step 5: Restarting container app revisions..."
APPS=("kbase-${ENVIRONMENT}-backend" "kbase-${ENVIRONMENT}-frontend")
for APP in "${APPS[@]}"; do
  az containerapp revision restart \
    --resource-group "$RESOURCE_GROUP" \
    --app "$APP" \
    --name "$(az containerapp revision list -g "$RESOURCE_GROUP" --name "$APP" --query '[0].name' -o tsv)" \
    2>/dev/null || true
done

echo ""
echo "==> Deployment complete!"
echo "    Frontend: $FRONTEND_URL"
echo "    Backend API: $BACKEND_URL/api/v1/docs"
