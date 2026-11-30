# Blog Platform (CSC4201 Project)

A microservice blogging platform: five Python (FastAPI) services plus PostgreSQL and RabbitMQ,
running on a GKE Autopilot cluster on Google Cloud. Images are stored in Artifact Registry.

## Services and owners

| Service | Path prefix | What it does | Owner |
|---|---|---|---|
| frontend | `/` | Web app (single-page app served as static files) | Abby |
| auth | `/api/auth` | Accounts, roles, RS256 tokens, public keys (JWKS) | Abby |
| notification | `/api/notifications` | Inbox, subscriptions, preferences, email | Abby |
| post | `/api/posts`, `/api/categories` | Posts, search, related posts, comment approval | Vince |
| comment | `/api/comments` | Comments and replies, the comment saga | Vince |

Shared infrastructure (cluster, ingress, RabbitMQ, Postgres, pipelines): Vince.

Every backend service serves interactive API docs at `<prefix>/docs`, for example `/api/auth/docs`.

## How the pieces talk

- **REST (synchronous):** the browser calls Auth, Post, Comment and Notification through the ingress.
- **RabbitMQ events (asynchronous):** topic exchange `blog.events`.
  - Auth publishes `UserRegistered` (Notification stores the email address).
  - Post publishes `PostPublished`, `PostDeleted`, `CommentAccepted`, `CommentRejected`.
  - Comment publishes `CommentSubmitted`.
  - Notification consumes `UserRegistered`, `PostPublished`, `CommentAccepted`.
- **Tokens:** Auth signs RS256 JWTs. Post, Comment and Notification verify them with the public
  key from `/api/auth/.well-known/jwks.json`, so nothing calls Auth on each request.

## Repo layout

```
services/<name>/    main.py, requirements.txt, Dockerfile for one service
k8s/<name>/         Deployment and Service for that service
k8s/ingress.yaml    routes each path prefix to a service
k8s/postgres.yaml   database (one instance, one database per service)
k8s/rabbitmq.yaml   message broker
.github/workflows/  one pipeline per service, plus infra.yml
tools/              test and demo scripts
```

## How build and deploy works

Each service has its own GitHub Actions workflow that runs only when files under
`services/<name>/` or `k8s/<name>/` change. It builds a Docker image, pushes it to Artifact Registry
(`us-central1-docker.pkg.dev/blog-project-av/blog-repo/<name>`), and deploys it to the GKE cluster
`blog-cluster`. `infra.yml` applies Postgres, RabbitMQ and the ingress. Pipelines authenticate with
a service account key stored in the GitHub secret `GCP_SA_KEY`.

## One-time cluster setup (secrets)

Secrets are created by hand and never committed. Use simple alphanumeric passwords.

```
# Vince: database password and the dev token secret (only needed for tools/make_token.py)
kubectl create secret generic blog-secrets \
  --from-literal=postgres-password='PICK_A_PASSWORD' \
  --from-literal=dev-jwt-secret='PICK_A_LONG_RANDOM_STRING'

# Abby: the token signing key, the first admin's password, and the demo accounts' password
openssl genrsa -out jwt_private.pem 2048
kubectl create secret generic auth-secrets \
  --from-file=jwt-private-key=jwt_private.pem \
  --from-literal=admin-password='PICK_AN_ADMIN_PASSWORD' \
  --from-literal=demo-password='PICK_A_DEMO_PASSWORD'
rm jwt_private.pem
```

Keep the same key in `auth-secrets` for the life of the project. If it changes, every issued token
stops working (users just log in again).

Optional, to send real email (without it, emails are only written to the Notification log):

```
kubectl create secret generic notification-secrets \
  --from-literal=smtp-host=smtp.gmail.com --from-literal=smtp-port=587 \
  --from-literal=smtp-user=you@gmail.com --from-literal=smtp-password='APP_PASSWORD' \
  --from-literal=smtp-from=you@gmail.com
```

Then push to `main`. Deploy order does not matter: services wait for the database and broker, and
Post, Comment and Notification fetch Auth's public key the first time they see a token.

## Logging in

Auth creates these accounts on startup:

| Username | Password | Role |
|---|---|---|
| `admin` | the `admin-password` you set | admin |
| `alice` | the `demo-password` you set | poster |
| `bob` | the `demo-password` you set | commenter |

Demo accounts exist because `SEED_DEMO_USERS` is `"true"` in `k8s/auth/deployment.yaml`. Set it to
`"false"` when you are done. New registrations start as `commenter`; log in as `admin` and open
**Admin** to promote someone to `poster`.

## Tests

All three need a running stack. `<URL>` is the ingress address, e.g. `http://34.1.2.3`.

```
# Backend end to end with real accounts (Auth -> Post/Comment -> events -> Notification)
python tools/demo_full.py <URL> --admin-password <ADMIN_PASSWORD>

# Post and Comment API with dev tokens. Only works if post/comment run with AUTH_MODE=dev.
python tools/demo.py <URL> --secret <DEV_JWT_SECRET>

# The web UI, driven in a simulated browser (register, post, comment, follow, admin, ...)
cd tools/ui_test && npm install && BASE_URL=<URL> ADMIN_PASSWORD=<ADMIN_PASSWORD> npm test
```

## Running locally

```
docker run -d --name pg -p 5432:5432 -e POSTGRES_USER=blog -e POSTGRES_PASSWORD=change-me postgres:16-alpine
docker run -d --name mq -p 5672:5672 -p 15672:15672 -e RABBITMQ_DEFAULT_USER=blog -e RABBITMQ_DEFAULT_PASS=change-me rabbitmq:3.13-management

export RABBITMQ_URL='amqp://blog:change-me@localhost:5672/%2F'
export AUTH_JWKS_URL='http://localhost:8003/api/auth/.well-known/jwks.json'
export JWT_PRIVATE_KEY="$(openssl genrsa 2048)"      # same value for Auth in this shell
B=postgresql+psycopg://blog:change-me@localhost:5432

cd services/auth         && ADMIN_PASSWORD=admin-pass-123 SEED_DEMO_USERS=true DATABASE_URL=$B/authdb uvicorn main:app --port 8003
cd services/notification && AUTH_MODE=jwks DATABASE_URL=$B/notificationdb uvicorn main:app --port 8004
cd services/post         && AUTH_MODE=jwks DATABASE_URL=$B/postdb         uvicorn main:app --port 8001
cd services/comment      && AUTH_MODE=jwks DATABASE_URL=$B/commentdb      uvicorn main:app --port 8002
cd services/frontend     && uvicorn main:app --port 8080
```

Run each in its own terminal. The browser app calls `/api/...` on its own origin, so locally it needs a
small gateway that routes by prefix like the ingress does. Without one, use the services' `/docs` pages
and the scripts above. Set `EVENTS_ENABLED=false` on a service to run it without RabbitMQ.

`errors.py`, `security.py`, `db.py` and `events.py` are copied into the services that use them so each
builds on its own. If you change one, change it in every service that has a copy.

## Working agreements

- Work on branches and merge through pull requests.
- Tell each other before editing `k8s/ingress.yaml`, `k8s/postgres.yaml`, `k8s/rabbitmq.yaml`, or the API/event docs.
