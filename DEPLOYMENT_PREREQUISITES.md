# Deployment Prerequisites (CI/CD + Kubernetes)

This checklist is the minimum setup to run GitHub Actions CD and deploy HireWise AI to Kubernetes.

## 1) Kubernetes and CI/CD prerequisites

Create these GitHub repository secrets:

- `KUBE_CONFIG_B64` (preferred; base64-encoded kubeconfig content)
- `KUBE_CONFIG` (optional fallback; raw kubeconfig content)
- `ACR_LOGIN_SERVER` (e.g. `myregistry.azurecr.io`)
- `ACR_USERNAME`
- `ACR_PASSWORD`
- `REDIS_URL` (managed Redis endpoint, e.g. `rediss://<host>:6379/0`)
- `REDIS_PASSWORD`
- `API_AUTH_KEY`
- `INTERNAL_SERVICE_AUTH_TOKEN`
- `OPENAI_API_KEY`
- `UI_AUTH_USERNAME`
- `UI_AUTH_PASSWORD`
- Optional: `LANGSMITH_API_KEY`
- Optional: `SLACK_WEBHOOK_URL`

The production workflow is: `.github/workflows/cd-prod.yml`.

Create the Redis password secret from terminal:

```bash
gh secret set REDIS_PASSWORD --repo <owner>/<repo> --body "<your-redis-password>"
```

## 2) Databases / state stores you must set up

## Required

1. **Redis** (queue/cache)
   - Used by orchestrator and matching services.
   - Managed Redis is expected in production manifests.
   - Set `REDIS_URL` in `k8s/production/configmap.yaml` to your provider endpoint.

2. **Orchestrator persistent SQLite volume**
   - Stores operational data at `/app/data/orchestrator.db`.
   - Also stores LangGraph checkpoints at `/app/data/langgraph_checkpoints.db`.
   - Provisioned as PVC `orchestrator-data` in `k8s/production/workloads.yaml`.

## Optional (if enabled in your environment)

3. **Skill taxonomy SQLite DB**
   - Enabled when `SKILL_TAXONOMY_DB_PATH` is set.
   - Add a dedicated PVC/mount if you use DB-backed taxonomy enrichment.

## 3) Buckets / object storage

## Required right now

- **None required by current code path** for core runtime.

## Recommended for production operations

1. **Backups bucket** (S3/GCS/Azure Blob)
   - Store scheduled backups for:
     - `orchestrator.db`
     - `langgraph_checkpoints.db`
     - Redis snapshots/export

2. **Artifact bucket** (optional)
   - Store long-term exports/reports if you want retention outside pod storage.

## 4) Kubernetes bootstrap steps

1. Ensure your kubeconfig in `KUBE_CONFIG_B64` or `KUBE_CONFIG` points to the target cluster and has namespace apply permissions.

2. Create namespace and resources:
   - `kubectl apply -k k8s/production`

3. Replace placeholders in `k8s/production/secret.template.yaml` before first deploy.

4. Ensure image pull permissions are available for ACR images:
   - `<acr-login-server>/<repo>-<service>:<sha>`

5. Trigger deployment:
   - Push to `prod` branch, or run workflow dispatch for `CD - Deploy to Production`.

## 5) Post-deploy checks

- `kubectl get pods -n hirewise-prod`
- `kubectl get svc -n hirewise-prod`
- `kubectl rollout status deployment/orchestrator -n hirewise-prod`
