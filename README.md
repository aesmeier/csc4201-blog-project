# Blog Platform (CSC4201 Project)

Microservice blogging platform. Five Python (FastAPI) services plus RabbitMQ, deployed to a
k3s Kubernetes cluster running on a Google Compute Engine VM.

## Services and owners

| Service | Path prefix | Owner |
|---|---|---|
| frontend | `/` | Abby |
| auth | `/api/auth` | Abby |
| notification | `/api/notifications` | Abby |
| post | `/api/posts`, `/api/categories` | Vince |
| comment | `/api/comments` | Vince |

Shared infrastructure (cluster, ingress, RabbitMQ, pipelines): Vince.

## Repo layout

```
services/<name>/    main.py, requirements.txt, Dockerfile for one service
k8s/<name>/         Deployment and Service for that service
k8s/ingress.yaml    routes each path prefix to a service
k8s/rabbitmq.yaml   message broker
.github/workflows/  one pipeline per service, plus infra.yml
```

## How build and deploy works

Each service has its own GitHub Actions workflow that runs only when files under
`services/<name>/` or `k8s/<name>/` change. It builds a Docker image, pushes it to
GitHub Container Registry, and deploys it to the cluster, so each service builds and
deploys independently. `infra.yml` applies the shared ingress and RabbitMQ manifests.

## One-time setup

1. Create the cluster and save its kubeconfig.
2. Add the repo secret `KUBECONFIG_B64` (base64 of the kubeconfig, no newlines).
3. Push to `main`. After each service's first successful run, set its package to
   Public in GitHub Packages so the cluster can pull it.
4. Check the deployment:
   ```
   kubectl get pods
   curl http://<cluster-ip>/api/auth/healthz
   ```

## Running a service locally

```
cd services/auth
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
SERVICE_NAME=auth API_PREFIX=/api/auth uvicorn main:app --reload --port 8080
```

Interactive API docs are at `http://localhost:8080/api/auth/docs`.

## Working agreements

- Work on branches and merge through pull requests.
- Tell each other before editing `k8s/ingress.yaml`, `k8s/rabbitmq.yaml`, or the API/event docs.
