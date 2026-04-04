# GitHub Actions CI/CD Guide

> Source of truth: the live workflows under `.github/workflows/`.
> This repository currently ships GitHub Actions plus Docker Compose-based production verification.
> It does not ship Kubernetes manifests or an automated Kubernetes deployment pipeline.

## Quick Answer

**For Your Prod Branch:**
- ✅ **GitHub Actions:** YES - use for building, testing, deploying
- ⚠️ **Wrapper Script:** NOT RECOMMENDED for CI/CD (use direct commands)
- ✅ **Kubernetes:** YES - recommended for production deployment
- ✅ **Test Suites:** YES - integrate pytest in CI pipeline

---

## Current CI/CD State Analysis

Your repository already has:
- ✅ `.github/workflows/ci.yml` - Unit tests, linting, milestone gates
- ✅ `.github/workflows/cd.yml` - Docker image publishing to Azure Container Registry (ACR)
- ✅ `.github/workflows/ci-e2e.yml` - End-to-end tests
- ✅ `.github/workflows/secret-scan.yml` - Security scanning

**What's Missing for Prod Branch:**
- ❌ Branch-specific deployment workflows (dev vs prod)
- ❌ Integration tests with production configuration
- ❌ Kubernetes deployment automation
- ❌ Production environment validation

---

## Recommended CI/CD Pipeline for Prod Branch

### Pipeline Flow

```
┌─────────────────────────────────────────────────────────────┐
│  Push to prod branch                                        │
└────────────────┬────────────────────────────────────────────┘
                 │
        ┌────────▼────────┐
        │  1. BUILD       │  Build Docker images
        │  - All services │  Tag with SHA + latest
        │  - Push to ACR  │
        └────────┬────────┘
                 │
        ┌────────▼────────┐
        │  2. TEST (PROD) │  Run tests with PRODUCTION config
        │  - Unit tests   │  (Redis auth, API auth, strict mode)
        │  - Integration  │
        │  - E2E tests    │
        └────────┬────────┘
                 │
        ┌────────▼────────┐
        │  3. VALIDATE    │  Security & compliance checks
        │  - Secret scan  │  - Container scanning
        │  - Dep check    │  - Policy validation
        └────────┬────────┘
                 │
        ┌────────▼────────┐
        │  4. DEPLOY      │  Deploy to Kubernetes
        │  - Staging      │  - Blue-green / Canary
        │  - Production   │  - Health checks
        └────────┬────────┘
                 │
        ┌────────▼────────┐
        │  5. VERIFY      │  Post-deployment validation
        │  - Smoke tests  │  - Metrics check
        │  - Notify team  │  - Rollback if needed
        └─────────────────┘
```

---

## Implementation: Direct Docker Compose Commands (Recommended) ⭐

**Use explicit configs in GitHub Actions:**

```yaml
# .github/workflows/ci-prod.yml
name: CI - Production Config

on:
  push:
    branches: [prod, production]
  pull_request:
    branches: [prod]

jobs:
  test-with-prod-config:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Create production .env
        run: |
          cat << EOF > .env
          REDIS_PASSWORD=${{ secrets.REDIS_PASSWORD }}
          API_AUTH_KEY=${{ secrets.API_AUTH_KEY }}
          INTERNAL_SERVICE_AUTH_TOKEN=${{ secrets.INTERNAL_SERVICE_AUTH_TOKEN }}
          OPENAI_API_KEY=${{ secrets.OPENAI_API_KEY }}
          OPENAI_MODEL=gpt-4o
          SECURITY_STRICT_MODE=true
          API_AUTH_ENABLED=true
          EOF

      - name: Start services (production config)
        run: |
          docker-compose \
            -f infra/docker-compose.yml \
            -f infra/docker-compose.prod.yml \
            --env-file .env \
            up -d

      - name: Wait for services
        run: |
          timeout 120 bash -c '
            until curl -f -H "X-API-Key: ${{ secrets.API_AUTH_KEY }}" \
              http://localhost:8000/health; do 
              echo "Waiting for orchestrator..."
              sleep 5
            done
          '

      - name: Run test suite
        run: |
          docker exec infra-orchestrator-1 pytest tests/ -v \
            --tb=short \
            --maxfail=5

      - name: Run production-specific tests
        run: |
          # Test Redis authentication
          if docker exec infra-redis-1 redis-cli PING 2>&1 | grep -q "NOAUTH"; then
            echo "✅ Redis auth is enforced"
          else
            echo "❌ Redis auth is NOT enforced"
            exit 1
          fi
          
          # Test API authentication
          if ! curl -f http://localhost:8000/api/jobs 2>&1; then
            echo "✅ API auth is enforced"
          else
            echo "❌ Unauthenticated request should fail"
            exit 1
          fi

      - name: Cleanup
        if: always()
        run: |
          docker-compose -f infra/docker-compose.yml \
            -f infra/docker-compose.prod.yml down -v
```

**Why This Approach:**
- ✅ Explicit and clear (no hidden logic)
- ✅ Easier to debug in CI logs
- ✅ Works reliably in detached HEAD state
- ✅ Standard practice for CI/CD

---

## Production Deployment with Kubernetes

### Complete Example Workflow

```yaml
# .github/workflows/deploy-prod.yml
name: Deploy to Production

on:
  push:
    branches: [prod]
    tags: ['v*']

env:
  REGISTRY: ${{ secrets.ACR_LOGIN_SERVER }}
  IMAGE_PREFIX: ${{ github.repository }}

jobs:
  build:
    name: Build & Push Images
    runs-on: ubuntu-latest
    outputs:
      image-tag: ${{ steps.meta.outputs.tags }}
    steps:
      - uses: actions/checkout@v4

      - uses: docker/setup-buildx-action@v3

      - uses: docker/login-action@v3
        with:
          registry: ${{ env.REGISTRY }}
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}

      - name: Build and push all services
        run: |
          for service in orchestrator matching fairness explanation escalation \
                        job_requirement resume_analysis localization skill_normalization; do
            echo "Building $service..."
            docker build \
              -t ${{ env.REGISTRY }}/${{ env.IMAGE_PREFIX }}-$service:${{ github.sha }} \
              -t ${{ env.REGISTRY }}/${{ env.IMAGE_PREFIX }}-$service:latest \
              -f services/$service/Dockerfile .
            docker push ${{ env.REGISTRY }}/${{ env.IMAGE_PREFIX }}-$service:${{ github.sha }}
            docker push ${{ env.REGISTRY }}/${{ env.IMAGE_PREFIX }}-$service:latest
          done

  integration-test:
    name: Integration Tests
    needs: build
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Pull images
        run: |
          for service in orchestrator matching fairness; do
            docker pull ${{ env.REGISTRY }}/${{ env.IMAGE_PREFIX }}-$service:${{ github.sha }}
          done

      - name: Run integration tests with prod config
        run: |
          # Use production compose config for testing
          export REDIS_PASSWORD="${{ secrets.REDIS_PASSWORD }}"
          docker-compose -f infra/docker-compose.yml -f infra/docker-compose.prod.yml up -d
          
          # Wait and test
          sleep 30
          docker exec infra-orchestrator-1 pytest tests/test_orchestrator_api.py -v

      - name: Cleanup
        if: always()
        run: docker-compose -f infra/docker-compose.yml -f infra/docker-compose.prod.yml down -v

  deploy-staging:
    name: Deploy to Staging (K8s)
    needs: integration-test
    runs-on: ubuntu-latest
    environment:
      name: staging
      url: https://staging.hirewise.ai
    steps:
      - uses: actions/checkout@v4

      - name: Configure kubectl
        uses: azure/setup-kubectl@v3

      - name: Set kubeconfig
        run: |
          mkdir -p $HOME/.kube
          echo "${{ secrets.KUBE_CONFIG_STAGING }}" | base64 -d > $HOME/.kube/config

      - name: Update image tags
        run: |
          cd k8s/overlays/staging
          kustomize edit set image orchestrator=${{ env.REGISTRY }}/${{ env.IMAGE_PREFIX }}-orchestrator:${{ github.sha }}

      - name: Deploy to staging
        run: |
          kubectl apply -k k8s/overlays/staging
          kubectl rollout status deployment/orchestrator -n hirewise-staging --timeout=5m

      - name: Smoke tests
        run: |
          STAGING_URL=$(kubectl get svc orchestrator -n hirewise-staging -o jsonpath='{.status.loadBalancer.ingress[0].ip}')
          curl -f http://$STAGING_URL:8000/health || exit 1

  deploy-production:
    name: Deploy to Production (K8s)
    needs: deploy-staging
    runs-on: ubuntu-latest
    environment:
      name: production
      url: https://hirewise.ai
    steps:
      - uses: actions/checkout@v4

      - name: Configure kubectl
        uses: azure/setup-kubectl@v3

      - name: Set kubeconfig
        run: |
          mkdir -p $HOME/.kube
          echo "${{ secrets.KUBE_CONFIG_PROD }}" | base64 -d > $HOME/.kube/config

      - name: Deploy with canary strategy
        run: |
          # Deploy canary (10% traffic)
          kubectl apply -f k8s/production/canary.yaml
          sleep 60
          
          # Check metrics
          if ! ./scripts/check-canary-metrics.sh; then
            echo "Canary failed metrics check, rolling back"
            kubectl rollout undo deployment/orchestrator -n hirewise-prod
            exit 1
          fi
          
          # Promote to full deployment
          kubectl apply -k k8s/overlays/production
          kubectl rollout status deployment/orchestrator -n hirewise-prod --timeout=10m

      - name: Verify production
        run: |
          kubectl get pods -n hirewise-prod
          curl -f https://hirewise.ai/health || exit 1

  notify:
    name: Notify Team
    needs: [build, integration-test, deploy-staging, deploy-production]
    if: always()
    runs-on: ubuntu-latest
    steps:
      - name: Send Slack notification
        run: |
          STATUS="${{ job.status }}"
          COLOR=$([[ "$STATUS" == "success" ]] && echo "good" || echo "danger")
          
          curl -X POST "${{ secrets.SLACK_WEBHOOK_URL }}" \
            -H 'Content-Type: application/json' \
            -d "{
              \"attachments\": [{
                \"color\": \"$COLOR\",
                \"title\": \"Production Deployment\",
                \"fields\": [
                  {\"title\": \"Status\", \"value\": \"$STATUS\", \"short\": true},
                  {\"title\": \"Branch\", \"value\": \"${{ github.ref_name }}\", \"short\": true},
                  {\"title\": \"Commit\", \"value\": \"${{ github.sha }}\", \"short\": false},
                  {\"title\": \"Triggered by\", \"value\": \"${{ github.actor }}\", \"short\": true}
                ]
              }]
            }"
```

---

## Required GitHub Secrets

Add these to your repository settings (`Settings > Secrets and variables > Actions`):

### For Docker Compose Testing
```
REDIS_PASSWORD=<secure-random-password>
API_AUTH_KEY=<secure-random-key>
INTERNAL_SERVICE_AUTH_TOKEN=<secure-random-token>
OPENAI_API_KEY=<your-openai-key>
```

### For Kubernetes Deployment
```
KUBE_CONFIG_STAGING=<base64-encoded-kubeconfig>
KUBE_CONFIG_PROD=<base64-encoded-kubeconfig>
SLACK_WEBHOOK_URL=<slack-webhook-for-notifications>
```

Generate secrets:
```bash
# Generate secure secrets
openssl rand -base64 32  # For REDIS_PASSWORD
openssl rand -hex 32     # For API_AUTH_KEY
openssl rand -hex 32     # For INTERNAL_SERVICE_AUTH_TOKEN

# Encode kubeconfig
cat ~/.kube/config | base64 -w 0
```

---

## Test Suite Integration

### Add Production-Specific Tests

Create `tests/test_production_config.py`:
```python
"""Tests that validate production configuration requirements."""
import os
import pytest
import redis
import requests

def test_redis_authentication_required():
    """Ensure Redis requires authentication in production."""
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    redis_password = os.getenv("REDIS_PASSWORD")
    
    if not redis_password:
        pytest.skip("REDIS_PASSWORD not set (dev mode)")
    
    # Should fail without password
    with pytest.raises(redis.AuthenticationError):
        r = redis.from_url(redis_url)
        r.ping()
    
    # Should succeed with password
    r = redis.from_url(redis_url, password=redis_password)
    assert r.ping()

def test_api_authentication_enabled():
    """Ensure API requires authentication."""
    api_auth_enabled = os.getenv("API_AUTH_ENABLED", "false")
    
    if api_auth_enabled.lower() != "true":
        pytest.skip("API_AUTH not enabled (dev mode)")
    
    # Unauthenticated request should fail
    response = requests.get("http://localhost:8000/api/jobs")
    assert response.status_code == 401
    
    # Authenticated request should succeed
    headers = {"X-API-Key": os.getenv("API_AUTH_KEY")}
    response = requests.get("http://localhost:8000/api/jobs", headers=headers)
    assert response.status_code == 200

def test_security_strict_mode_enabled():
    """Ensure SECURITY_STRICT_MODE is enabled in production."""
    strict_mode = os.getenv("SECURITY_STRICT_MODE", "false")
    
    # In production, this should always be true
    if os.getenv("CI") and os.getenv("GITHUB_REF") == "refs/heads/prod":
        assert strict_mode.lower() == "true", "SECURITY_STRICT_MODE must be true in production"
```

---

## Summary: What to Use When

| Environment | Configuration Method | Command |
|-------------|---------------------|---------|
| **Local Development** | Dev compose overlay | `make up-dev` or `docker-compose -f infra/docker-compose.yml -f infra/docker-compose.dev.yml up -d` |
| **Local Production Testing** | Prod compose overlay | `make up-prod` or `docker-compose -f infra/docker-compose.yml -f infra/docker-compose.prod.yml up -d` |
| **GitHub Actions CI** | Direct docker-compose | `docker-compose -f infra/docker-compose.yml -f infra/docker-compose.prod.yml up -d` |
| **Production Deployment** | Kubernetes manifests | `kubectl apply -k k8s/overlays/production` |

## Your Action Plan

1. ✅ **Use `make up-dev` for local development** (no auth, quick iteration)
2. ✅ **Use `make up-prod` to test production config locally** (Redis auth, API auth)
3. ✅ **Add `cd-prod.yml` workflow** for production pipeline
4. ✅ **Create Kubernetes manifests** in `k8s/` directory
5. ✅ **Add production tests** in `tests/test_production_config.py`
6. ✅ **Configure GitHub secrets** for CI/CD
7. ✅ **Set up staging + production K8s clusters**
8. ✅ **Test the full pipeline** with a dummy commit to `prod` branch

Simple and explicit commands for all environments! 🎯
