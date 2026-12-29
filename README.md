# Django on AWS Fargate: a deployment demo

A small Django REST API packaged the way I would hand over a "containerise and deploy on AWS" job: one image that runs the same locally and in the cloud, a CloudFormation template for ECS Fargate with auto scaling, logs and an alarm, and a CI pipeline.

This is a personal demo project. It is not client or employer work.

## What is here

| Part | File | What it does |
|---|---|---|
| API | `tasks/`, `config/` | A task list: create, list, filter, update, delete. Django 5.2 and Django REST Framework |
| Health check | `config/health.py` | `/healthz` checks the database and answers the load balancer |
| Image | `Dockerfile`, `entrypoint.sh` | Slim Python image, non-root user, gunicorn, static files served by WhiteNoise |
| Local stack | `docker-compose.yml` | The API with PostgreSQL |
| AWS | `deploy/fargate.yml` | Load balancer, Fargate service, auto scaling, logs, alarm, secrets |
| CI | `.github/workflows/ci.yml` | Tests, then an image build and a smoke test |

## Architecture

```
Internet
   |
   v
Application Load Balancer  (port 80, health check on /healthz)
   |
   v
ECS service on Fargate     (1 to 4 tasks, scaled on average CPU)
   |-- container: gunicorn + Django, port 8000
   |-- logs    -> CloudWatch Logs (14 days)
   |-- secrets <- Secrets Manager (SECRET_KEY, DATABASE_URL)
   v
PostgreSQL                 (optional: bring your own, e.g. RDS)
```

Decisions worth knowing about:

- **Configuration comes from the environment.** Nothing environment-specific is baked into the image. The app refuses to start without `DJANGO_SECRET_KEY` unless debug mode is on.
- **The health check runs before Django's host check.** The load balancer calls each task by its private IP address, which is not in `ALLOWED_HOSTS`. Answering `/healthz` in middleware keeps the check working without allowing every host. Every other path still rejects unknown hosts.
- **Tasks only accept traffic from the load balancer.** The task security group names the load balancer's security group as its only source.
- **The application role has no permissions.** The app calls no AWS APIs, so it gets none. A separate execution role lets ECS pull the image, write logs and read two secrets.
- **Deploys roll themselves back.** The ECS deployment circuit breaker is on: a new version that never passes its health check is replaced by the previous one.
- **Scale out fast, scale in slowly.** Target tracking holds average CPU at 60%, with a 60-second cooldown to add tasks and 300 seconds to remove them.

## Run it locally

Without Docker (SQLite):

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
export DJANGO_DEBUG=1
.venv/bin/python manage.py migrate
.venv/bin/python manage.py test
.venv/bin/python manage.py runserver
```

With Docker and PostgreSQL:

```bash
docker compose up --build
```

Then:

```bash
curl http://localhost:8000/healthz
curl -X POST -H "Content-Type: application/json" -d '{"title":"First task"}' http://localhost:8000/api/tasks/
curl "http://localhost:8000/api/tasks/?done=false"
```

| Method | Path | Purpose |
|---|---|---|
| GET | `/healthz` | 200 when the database answers, 503 when it does not |
| GET, POST | `/api/tasks/` | List (paginated, `?done=true` or `false`) and create |
| GET, PATCH, PUT, DELETE | `/api/tasks/<id>/` | Read, update, delete |

## Deploy to AWS

You need an AWS account, the AWS CLI signed in with a role limited to this work, and Docker. Replace the region and account ID.

1. Create a repository and push the image:

```bash
aws ecr create-repository --repository-name django-fargate-demo
aws ecr get-login-password | docker login --username AWS --password-stdin 123456789012.dkr.ecr.ap-south-1.amazonaws.com
docker build --platform linux/amd64 -t 123456789012.dkr.ecr.ap-south-1.amazonaws.com/django-fargate-demo:v1 .
docker push 123456789012.dkr.ecr.ap-south-1.amazonaws.com/django-fargate-demo:v1
```

2. Create the stack, using your default VPC and two of its public subnets:

```bash
aws cloudformation deploy \
  --stack-name django-fargate-demo \
  --template-file deploy/fargate.yml \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides \
    VpcId=vpc-xxxxxxxx \
    SubnetIds=subnet-aaaaaaaa,subnet-bbbbbbbb \
    ImageUri=123456789012.dkr.ecr.ap-south-1.amazonaws.com/django-fargate-demo:v1
```

3. Get the address and test it:

```bash
aws cloudformation describe-stacks --stack-name django-fargate-demo --query "Stacks[0].Outputs"
```

### Database

Left as it is, the stack runs on SQLite inside the container. That is enough to show the deployment working, and nothing more: the data is lost whenever the task restarts, and the template holds the service at one task because two tasks would mean two databases.

For a real database, store a connection string in Secrets Manager and pass its ARN:

```bash
aws secretsmanager create-secret --name demo/database-url --secret-string "postgres://user:password@host:5432/name"
# then add to --parameter-overrides:  DatabaseUrlSecretArn=arn:aws:secretsmanager:...
```

With `DatabaseUrlSecretArn` set, auto scaling between `MinTasks` and `MaxTasks` is enabled. The database's security group must allow port 5432 from the task security group.

### Migrations

On SQLite the container migrates on start. With a real database, several tasks can start together, so migrations run once as a separate task before each deploy:

```bash
aws ecs run-task --cluster <ClusterName> --launch-type FARGATE \
  --task-definition <task definition> \
  --network-configuration "awsvpcConfiguration={subnets=[subnet-aaaaaaaa],securityGroups=[sg-xxxxxxxx],assignPublicIp=ENABLED}" \
  --overrides '{"containerOverrides":[{"name":"web","command":["python","manage.py","migrate","--noinput"]}]}'
```

### Release a new version, and roll back

Push a new image tag and run the same `cloudformation deploy` command with the new `ImageUri`. ECS starts the new tasks, waits for them to pass the health check, then stops the old ones.

To roll back, deploy again with the previous tag. If a release never becomes healthy, the circuit breaker does this on its own.

### Logs and the alarm

```bash
aws logs tail <LogGroupName> --follow
```

The alarm fires when the service returns five or more 5xx responses a minute for three minutes. It notifies nobody until you add an SNS topic to `AlarmActions`.

### What it costs

Rough figures for one task left running all month, at 2026 list prices in a typical region. Check the AWS Pricing Calculator for your region before relying on them.

| Item | Roughly, per month |
|---|---|
| Application Load Balancer | $16 to $18, plus usage |
| Fargate task, 0.25 vCPU and 0.5 GB | $9 to $10 |
| Public IPv4 addresses (load balancer and task) | $7 to $11 |
| Secrets Manager, CloudWatch Logs | about $1 |
| **Total** | **about $35 to $40** |

The load balancer is the largest fixed cost. Delete the stack when you are not showing it to anyone.

### Tear down

```bash
aws cloudformation delete-stack --stack-name django-fargate-demo
aws ecr delete-repository --repository-name django-fargate-demo --force
```

## The CI pipeline, line by line

`.github/workflows/ci.yml` runs on every push to `main` and every pull request.

| Step | Why it is there |
|---|---|
| `permissions: contents: read` | The pipeline can read the code and nothing else |
| `actions/checkout` | Downloads the repository onto the build machine |
| `actions/setup-python` with `cache: pip` | Installs Python 3.12 and reuses downloaded packages between runs |
| `manage.py check` | Django's own configuration checks |
| `makemigrations --check --dry-run` | Fails if a model was changed without a migration |
| `manage.py test` | The test suite, on SQLite |
| `build` job, `needs: test` | An image is only built from code that passed the tests |
| `docker run` then `curl /healthz` | Starts the real image and calls the health check, so a container that cannot boot fails the build |

It does not deploy. Deploying from CI means giving GitHub an AWS role (through OIDC, never stored keys), which is the natural next step.

## What has and has not been run

| Check | Status |
|---|---|
| Test suite (9 tests) | Passes on Python 3.12 with SQLite |
| App under gunicorn with production settings | Run locally: health check, API, static files and host rejection all behave as described |
| CloudFormation template | Passes `cfn-lint`. **Not yet deployed to an AWS account** |
| Docker image | Built by the CI pipeline on every push, then started and called on `/healthz` |
| Compose file with PostgreSQL | Parses as YAML. **Not yet run** |
| CI workflow | Runs on GitHub Actions: both jobs pass |
| PostgreSQL | Not yet run against; the tests use SQLite |

## What is deliberately left out

- **HTTPS.** The listener is HTTP so the demo needs no domain or certificate. Real use needs an ACM certificate, an HTTPS listener, a redirect from port 80, then `DJANGO_SSL_REDIRECT=1` and HSTS.
- **Authentication.** The API is open. A real service would require a login or token.
- **A managed database.** RDS would triple the cost of the demo.
- **Private subnets.** Tasks sit in public subnets with a public IP to avoid a NAT gateway. They still only accept traffic from the load balancer.
- **Deployment from CI.**
