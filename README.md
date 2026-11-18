# Blog Platform (CSC4201 Project)

Microservice blogging platform. Five Python (FastAPI) services plus RabbitMQ, deployed to a
GKE Autopilot cluster on Google Cloud. Images are stored in Artifact Registry.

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
Artifact Registry (`us-central1-docker.pkg.dev/blog-project-av/blog-repo/<name>`), and
deploys it to the GKE cluster `blog-cluster`, so each service builds and deploys
independently. `infra.yml` applies the shared ingress and RabbitMQ manifests.

Pipelines authenticate with a Google Cloud service account whose JSON key is stored in
the GitHub secret `GCP_SA_KEY`.

## Checking the deployment

```
gcloud container clusters get-credentials blog-cluster --region us-central1
kubectl get pods
kubectl get ingress blog
curl http://<INGRESS_IP>/api/auth/healthz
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
- Check for workflow updates
