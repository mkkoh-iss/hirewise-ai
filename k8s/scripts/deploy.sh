#!/usr/bin/env bash
# deploy.sh — Deploy HireWise AI to DigitalOcean Kubernetes (DOKS)
#
# Prerequisites:
#   1. doctl CLI authenticated:  doctl auth init
#   2. DOKS cluster created:     doctl kubernetes cluster create hirewise --region sgp1 --size s-2vcpu-4gb --count 3
#   3. DOCR registry created:    doctl registry create hirewise
#   4. kubectl context set:      doctl kubernetes cluster kubeconfig save hirewise
#   5. nginx-ingress installed:  see comments in ingress.yaml
#
# Usage:
#   ./k8s/scripts/deploy.sh [staging|production]

set -euo pipefail

OVERLAY="${1:-production}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
K8S_DIR="$(dirname "$SCRIPT_DIR")"
REPO_ROOT="$(dirname "$K8S_DIR")"
REGISTRY="${DOCR_REGISTRY:-registry.digitalocean.com/hirewise}"

echo "==> Deploying HireWise AI ($OVERLAY)"
echo "    Registry: $REGISTRY"
echo ""

# -------------------------------------------------------
# 1. Build and push images
# -------------------------------------------------------
SERVICES=(orchestrator sse job-requirement resume-analysis matching fairness explanation escalation)
DOCKERFILES=(
  services/orchestrator/Dockerfile
  services/sse/Dockerfile
  services/job_requirement/Dockerfile
  services/resume_analysis/Dockerfile
  services/matching/Dockerfile
  services/fairness/Dockerfile
  services/explanation/Dockerfile
  services/escalation/Dockerfile
)

echo "==> Authenticating with DigitalOcean Container Registry"
doctl registry login

TAG="${IMAGE_TAG:-$(git -C "$REPO_ROOT" rev-parse --short HEAD)}"
echo "==> Image tag: $TAG"

for i in "${!SERVICES[@]}"; do
  svc="${SERVICES[$i]}"
  df="${DOCKERFILES[$i]}"
  echo "  Building $svc..."
  docker build -t "$REGISTRY/$svc:$TAG" -t "$REGISTRY/$svc:latest" \
    -f "$REPO_ROOT/$df" "$REPO_ROOT"
  docker push "$REGISTRY/$svc:$TAG"
  docker push "$REGISTRY/$svc:latest"
done

# -------------------------------------------------------
# 2. Create namespace + secrets (if missing)
# -------------------------------------------------------
echo ""
echo "==> Ensuring namespace exists"
kubectl apply -f "$K8S_DIR/base/namespace.yaml"

if ! kubectl get secret hirewise-secrets -n hirewise >/dev/null 2>&1; then
  echo ""
  echo "WARNING: hirewise-secrets not found."
  echo "Create it with:"
  echo "  kubectl create secret generic hirewise-secrets \\"
  echo "    --from-literal=OPENAI_API_KEY=\$OPENAI_API_KEY \\"
  echo "    --from-literal=INTERNAL_SERVICE_AUTH_TOKEN=\$(openssl rand -hex 32) \\"
  echo "    --from-literal=REDIS_PASSWORD=\$(openssl rand -base64 32) \\"
  echo "    --from-literal=BREAK_GLASS_API_AUTH_KEY='' \\"
  echo "    --from-literal=BREAK_GLASS_UI_BASIC_AUTH_PASSWORD='' \\"
  echo "    --from-literal=LANGSMITH_API_KEY='' \\"
  echo "    --from-literal=RESTRICTED_REASONING_AES_KEY='' \\"
  echo "    --namespace=hirewise"
  echo ""
  read -rp "Continue anyway? (y/N) " yn
  [[ "$yn" =~ ^[Yy]$ ]] || exit 1
fi

# -------------------------------------------------------
# 3. Apply manifests via Kustomize
# -------------------------------------------------------
echo ""
echo "==> Applying $OVERLAY overlay"
kubectl apply -k "$K8S_DIR/overlays/$OVERLAY"

# -------------------------------------------------------
# 4. Update image tags (rolling update)
# -------------------------------------------------------
echo ""
echo "==> Setting image tags to $TAG"
for svc in "${SERVICES[@]}"; do
  # Deployments use the service name; match accordingly
  dep_name="$svc"
  if kubectl get deployment "$dep_name" -n hirewise >/dev/null 2>&1; then
    kubectl set image "deployment/$dep_name" "$svc=$REGISTRY/$svc:$TAG" -n hirewise
  fi
done

# Workers share the orchestrator image
for worker in orchestrator-worker orchestrator-candidate-gen-worker; do
  if kubectl get deployment "$worker" -n hirewise >/dev/null 2>&1; then
    kubectl set image "deployment/$worker" "*=$REGISTRY/orchestrator:$TAG" -n hirewise
  fi
done

# -------------------------------------------------------
# 5. Wait for rollout
# -------------------------------------------------------
echo ""
echo "==> Waiting for rollouts to complete"
for svc in "${SERVICES[@]}"; do
  kubectl rollout status "deployment/$svc" -n hirewise --timeout=300s || true
done

echo ""
echo "==> Deployment complete!"
echo "    Run 'kubectl get pods -n hirewise' to check status."
