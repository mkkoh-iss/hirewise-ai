# Kubernetes Deployment Guide for HireWise AI

## Overview

## Current Project Security Note

For this school project deployment, HTTPS ingress is not enabled in AKS because Azure AGIC onboarding is out of scope for cost reasons.
As a result, `SECURITY_STRICT_MODE` is intentionally set to `false` in `k8s/production/configmap.yaml`.
When HTTPS termination is introduced (for example via AGIC or another ingress controller with TLS), set `SECURITY_STRICT_MODE` back to `true` and keep `CSRF_COOKIE_SECURE=true`.

For **production deployments**, you should use **Kubernetes** instead of docker-compose. Docker Compose is great for local development, but Kubernetes provides:

- 🔄 **Auto-scaling** based on load
- 🛡️ **Self-healing** (automatic restarts)
- 🔐 **Secrets management** (encrypted credentials)
- 🌐 **Load balancing** across multiple instances
- 📊 **Rolling updates** with zero downtime
- 🔍 **Health checks** and monitoring

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                     Kubernetes Cluster                   │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  ┌──────────────┐     ┌──────────────┐                 │
│  │  Orchestrator │────▶│    Redis     │                 │
│  │  (3 replicas) │     │  (StatefulSet)│                │
│  └──────┬───────┘     └──────────────┘                 │
│         │                                                │
│         ├──────┬──────┬──────┬──────┬──────┬──────┐     │
│         ▼      ▼      ▼      ▼      ▼      ▼      ▼     │
│    ┌────┐  ┌────┐ ┌────┐ ┌────┐ ┌────┐ ┌────┐ ┌────┐  │
│    │Job │  │Resume Loc  │Skill│Match│Fair│Expl│Esc │  │
│    │Req │  │Analysis│    │Norm │    │    │    │    │  │
│    └────┘  └────┘ └────┘ └────┘ └────┘ └────┘ └────┘  │
│   (2 reps) (2 reps)(2 reps)(2 reps)(2 reps)(2 reps)    │
│                                                          │
│  ┌──────────────────────────────────────────────────┐   │
│  │         Ingress / Load Balancer                   │   │
│  │  (nginx-ingress / AWS ALB / GCP LB)              │   │
│  └──────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────┘
```

---

## File Structure

Create this directory structure in your repo:

```
k8s/
├── base/                           # Common configurations
│   ├── namespace.yaml
│   ├── configmap.yaml
│   ├── secrets.yaml               # Template (DO NOT commit actual secrets)
│   └── redis/
│       ├── statefulset.yaml
│       ├── service.yaml
│       └── pvc.yaml               # Persistent storage
│
├── services/                       # Microservices
│   ├── orchestrator/
│   │   ├── deployment.yaml
│   │   ├── service.yaml
│   │   ├── hpa.yaml               # Horizontal Pod Autoscaler
│   │   └── ingress.yaml
│   ├── matching/
│   │   ├── deployment.yaml
│   │   └── service.yaml
│   └── [other services...]
│
├── overlays/                       # Environment-specific
│   ├── development/
│   │   └── kustomization.yaml
│   ├── staging/
│   │   └── kustomization.yaml
│   └── production/
│       ├── kustomization.yaml
│       ├── resource-limits.yaml   # Production resource limits
│       └── replicas.yaml          # Production replica counts
│
└── scripts/
    ├── deploy.sh                   # Deployment helper script
    └── rollback.sh                 # Rollback script
```

---

## Example Kubernetes Manifests

### 1. Namespace
```yaml
# k8s/base/namespace.yaml
apiVersion: v1
kind: Namespace
metadata:
  name: hirewise-prod
  labels:
    app: hirewise-ai
    environment: production
```

### 2. Redis (StatefulSet with Authentication)
```yaml
# k8s/base/redis/statefulset.yaml
apiVersion: apps/v1
kind: StatefulSet
metadata:
  name: redis
  namespace: hirewise-prod
spec:
  serviceName: redis
  replicas: 1
  selector:
    matchLabels:
      app: redis
  template:
    metadata:
      labels:
        app: redis
    spec:
      containers:
      - name: redis
        image: redis:7-alpine
        command:
          - redis-server
          - --requirepass
          - $(REDIS_PASSWORD)
          - --maxmemory
          - 256mb
          - --maxmemory-policy
          - allkeys-lru
        env:
        - name: REDIS_PASSWORD
          valueFrom:
            secretKeyRef:
              name: hirewise-secrets
              key: redis-password
        ports:
        - containerPort: 6379
          name: redis
        volumeMounts:
        - name: redis-data
          mountPath: /data
        resources:
          requests:
            memory: "128Mi"
            cpu: "100m"
          limits:
            memory: "512Mi"
            cpu: "500m"
        livenessProbe:
          exec:
            command:
            - redis-cli
            - --raw
            - incr
            - ping
          initialDelaySeconds: 10
          periodSeconds: 10
        readinessProbe:
          exec:
            command:
            - redis-cli
            - ping
          initialDelaySeconds: 5
          periodSeconds: 5
  volumeClaimTemplates:
  - metadata:
      name: redis-data
    spec:
      accessModes: ["ReadWriteOnce"]
      resources:
        requests:
          storage: 10Gi
```

### 3. Orchestrator Service
```yaml
# k8s/services/orchestrator/deployment.yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: orchestrator
  namespace: hirewise-prod
spec:
  replicas: 3
  selector:
    matchLabels:
      app: orchestrator
  template:
    metadata:
      labels:
        app: orchestrator
        version: v1
    spec:
      containers:
      - name: orchestrator
        image: yourregistry.azurecr.io/hirewise-ai-orchestrator:latest
        ports:
        - containerPort: 8000
          name: http
        env:
        - name: REDIS_URL
          value: "redis://redis:6379/0"
        - name: REDIS_PASSWORD
          valueFrom:
            secretKeyRef:
              name: hirewise-secrets
              key: redis-password
        - name: OPENAI_API_KEY
          valueFrom:
            secretKeyRef:
              name: hirewise-secrets
              key: openai-api-key
        - name: API_AUTH_KEY
          valueFrom:
            secretKeyRef:
              name: hirewise-secrets
              key: api-auth-key
        - name: INTERNAL_SERVICE_AUTH_TOKEN
          valueFrom:
            secretKeyRef:
              name: hirewise-secrets
              key: internal-service-auth-token
        - name: SECURITY_STRICT_MODE
          value: "true"
        - name: API_AUTH_ENABLED
          value: "true"
        envFrom:
        - configMapRef:
            name: hirewise-config
        resources:
          requests:
            memory: "256Mi"
            cpu: "200m"
          limits:
            memory: "1Gi"
            cpu: "1000m"
        livenessProbe:
          httpGet:
            path: /health
            port: 8000
          initialDelaySeconds: 30
          periodSeconds: 10
        readinessProbe:
          httpGet:
            path: /health
            port: 8000
          initialDelaySeconds: 10
          periodSeconds: 5
        volumeMounts:
        - name: data
          mountPath: /app/data
      volumes:
      - name: data
        persistentVolumeClaim:
          claimName: orchestrator-data
---
apiVersion: v1
kind: Service
metadata:
  name: orchestrator
  namespace: hirewise-prod
spec:
  selector:
    app: orchestrator
  ports:
  - port: 8000
    targetPort: 8000
    name: http
  type: ClusterIP
---
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: orchestrator-hpa
  namespace: hirewise-prod
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: orchestrator
  minReplicas: 3
  maxReplicas: 10
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70
  - type: Resource
    resource:
      name: memory
      target:
        type: Utilization
        averageUtilization: 80
```

### 4. Secrets (Template - DO NOT COMMIT ACTUAL VALUES)
```yaml
# k8s/base/secrets.yaml.template
apiVersion: v1
kind: Secret
metadata:
  name: hirewise-secrets
  namespace: hirewise-prod
type: Opaque
stringData:
  redis-password: "REPLACE_WITH_ACTUAL_PASSWORD"
  openai-api-key: "REPLACE_WITH_ACTUAL_KEY"
  api-auth-key: "REPLACE_WITH_ACTUAL_KEY"
  internal-service-auth-token: "REPLACE_WITH_ACTUAL_TOKEN"
```

**⚠️ IMPORTANT:** Create secrets using `kubectl create secret` or external secret managers (AWS Secrets Manager, Azure Key Vault, HashiCorp Vault):

```bash
kubectl create secret generic hirewise-secrets \
  --from-literal=redis-password=$(openssl rand -base64 32) \
  --from-literal=openai-api-key=$OPENAI_API_KEY \
  --from-literal=api-auth-key=$(openssl rand -hex 32) \
  --from-literal=internal-service-auth-token=$(openssl rand -hex 32) \
  --namespace=hirewise-prod
```

---

## Deployment Workflow

### Option 1: GitHub Actions + Kubernetes (Recommended)

Your `.github/workflows/cd-prod.yml` should:
1. ✅ Build Docker images → Push to ACR
2. ✅ Run integration tests with prod config
3. ✅ Deploy to Kubernetes cluster
4. ✅ Run smoke tests
5. ✅ Send notifications

### Option 2: GitOps with ArgoCD/Flux

```yaml
# argocd/application.yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: hirewise-prod
  namespace: argocd
spec:
  project: default
  source:
    repoURL: https://github.com/your-org/hirewise-ai
    targetRevision: prod
    path: k8s/overlays/production
  destination:
    server: https://kubernetes.default.svc
    namespace: hirewise-prod
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
```

---

## Migration from Docker Compose

### Step 1: Convert Compose to K8s (Automated)
```bash
# Install kompose (docker-compose to k8s converter)
curl -L https://github.com/kubernetes/kompose/releases/download/v1.31.2/kompose-linux-amd64 -o kompose
chmod +x kompose

# Convert
./kompose convert -f infra/docker-compose.yml -f infra/docker-compose.prod.yml -o k8s/generated/
```

### Step 2: Manual Refinements
- Add health checks (liveness/readiness probes)
- Configure resource limits (CPU/memory)
- Set up autoscaling (HPA)
- Configure persistent volumes
- Add network policies

### Step 3: Test Locally with Minikube/Kind
```bash
# Start local Kubernetes
minikube start

# Apply manifests
kubectl apply -k k8s/overlays/development

# Port-forward to test
kubectl port-forward svc/orchestrator 8000:8000 -n hirewise-dev
```

### Step 4: Deploy to Cloud
```bash
# AWS EKS
eksctl create cluster --name hirewise-prod --region us-west-2

# GCP GKE
gcloud container clusters create hirewise-prod --zone us-central1-a

# Azure AKS
az aks create --resource-group hirewise-rg --name hirewise-prod

# Apply production manifests
kubectl apply -k k8s/overlays/production
```

---

## Monitoring & Observability

### Install Prometheus + Grafana
```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm install prometheus prometheus-community/kube-prometheus-stack \
  --namespace monitoring --create-namespace
```

### ServiceMonitor for Your App
```yaml
apiVersion: monitoring.coreos.com/v1
kind: ServiceMonitor
metadata:
  name: orchestrator-metrics
  namespace: hirewise-prod
spec:
  selector:
    matchLabels:
      app: orchestrator
  endpoints:
  - port: http
    path: /metrics
```

---

## Rollback Strategy

```bash
# View deployment history
kubectl rollout history deployment/orchestrator -n hirewise-prod

# Rollback to previous version
kubectl rollout undo deployment/orchestrator -n hirewise-prod

# Rollback to specific revision
kubectl rollout undo deployment/orchestrator --to-revision=3 -n hirewise-prod
```

---

## Summary: Docker Compose vs Kubernetes

| Aspect | Docker Compose (Dev/Local) | Kubernetes (Prod) |
|--------|---------------------------|-------------------|
| **Wrapper Script** | ✅ Use `docker-compose-auto.ps1` | ❌ Not applicable |
| **Configuration** | `docker-compose.yml` + overlays | YAML manifests |
| **Secrets** | `.env` file | `kubectl create secret` |
| **Scaling** | Manual (`docker-compose up --scale`) | Automatic (HPA) |
| **Health Checks** | Limited | Advanced probes |
| **Load Balancing** | None | Built-in |
| **Updates** | `docker-compose up -d` | Rolling updates |
| **Monitoring** | Docker stats | Prometheus/Grafana |

---

## Next Steps

1. ✅ **Keep using docker-compose for local development** (with the wrapper script)
2. ✅ **Use direct docker-compose commands in GitHub Actions** (CI tests)
3. ✅ **Deploy to Kubernetes for production** (staging, prod environments)
4. ✅ **Use GitHub Actions to orchestrate deployments** (see `cd-prod.yml`)

Your wrapper script is perfect for **local development workflow** but **not needed for production** since Kubernetes handles everything! 🎉
