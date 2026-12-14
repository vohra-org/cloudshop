# CloudShop — AWS Cloud-Native E-Commerce Platform

CloudShop is a hands-on DevOps and cloud engineering project that demonstrates a containerized Python API, a static web frontend, identity management, private PostgreSQL, asynchronous order processing, infrastructure as code, and GitHub Actions automation on AWS.

The project uses a **transactional outbox** to keep order creation and event persistence atomic, with separate ECS Fargate services for publishing events and processing orders. It is a development-environment reference implementation, not a fully production-hardened commerce system.

## Contents

- [Architecture](#architecture)
- [Repository structure](#repository-structure)
- [Infrastructure deep dive](#infrastructure-deep-dive)
- [Application and database](#application-and-database)
- [Authentication](#authentication)
- [Order lifecycle](#order-lifecycle)
- [Deployment prerequisites](#deployment-prerequisites)
- [Manual deployment](#manual-deployment)
- [GitHub Actions CI/CD](#github-actions-cicd)
- [Testing](#testing)
- [Troubleshooting](#troubleshooting)
- [Security and production improvements](#security-and-production-improvements)
- [Cleanup](#cleanup)

## Architecture

```mermaid
flowchart TD
    U[Browser] -->|HTTPS| CF[CloudFront]
    U <-->|OAuth authorization code + PKCE| COG[Cognito user pool]
    CF -->|Default behavior / OAC| S3[Private S3 frontend]
    CF -->|/api/* HTTP| ALB[Public Application Load Balancer]
    subgraph VPC[VPC 10.20.0.0/16 - two AZs]
        subgraph PUB[Public subnets]
            ALB
            NAT[NAT gateway - AZ1]
        end
        subgraph APP[Private application subnets]
            API[ECS Fargate API - 2 tasks]
            D[ECS dispatcher - 1 task]
            W[ECS worker - 1 task]
            INIT[One-off database init task]
        end
        subgraph DB[Isolated database subnets]
            PG[(RDS PostgreSQL)]
        end
        ALB -->|8080| API
        API -->|5432| PG
        D -->|5432| PG
        W -->|5432| PG
        INIT -->|5432| PG
        API -. outbound .-> NAT
        D -. outbound .-> NAT
        W -. outbound .-> NAT
        INIT -. outbound .-> NAT
    end
    D -->|Publish| Q[SQS orders queue]
    Q -->|Long polling| W
    Q -->|Redrive after retries| DLQ[Dead-letter queue]
    API -. JWT keys .-> COG
    INIT --> SM[Secrets Manager]
    API --> SM
    D --> SM
    W --> SM
    ECR[ECR image repository] -. Image pulls .-> APP
    APP -. Logs .-> CW[CloudWatch Logs]
```

The AWS service arrows represent logical interactions; outbound calls from private tasks use the NAT gateway. CloudFront is the intended public frontend entry point. The current ALB also allows direct public HTTP traffic.

| Layer | Technology / implementation |
|---|---|
| Frontend | HTML, CSS, vanilla JavaScript; private S3 with CloudFront OAC |
| API | Python 3.12, Flask, Gunicorn, port 8080 |
| Containers | Docker, Amazon ECR, Amazon ECS on Fargate |
| Database | Amazon RDS for PostgreSQL, psycopg 3 |
| Authentication | Amazon Cognito, OAuth 2.0 authorization code with PKCE, JWT/PyJWT |
| Messaging | Amazon SQS standard queue and DLQ |
| Configuration | SSM Parameter Store and Secrets Manager |
| Infrastructure | Terraform, AWS provider 6.x (lock file: 6.67.0) |
| Automation | GitHub Actions, AWS IAM OIDC federation |
| Observability | CloudWatch Logs and ALB health checks |

## Repository structure

```text
cloudshop/
├── .github/
│   └── workflows/
│       └── cloudshop-ci.yml
├── app/
│   ├── Dockerfile
│   ├── app.py
│   ├── background_db.py
│   ├── init_db.py
│   ├── dispatcher.py
│   └── worker.py
├── frontend/
│   └── index.html
├── terraform/
│   ├── .terraform.lock.hcl
│   ├── alb.tf
│   ├── backend.tf
│   ├── cloudfront.tf
│   ├── cognito.tf
│   ├── data.tf
│   ├── database-init.tf
│   ├── dispatcher.tf
│   ├── ecs.tf
│   ├── frontend.tf
│   ├── iam.tf
│   ├── network.tf
│   ├── outputs.tf
│   ├── providers.tf
│   ├── rds.tf
│   ├── secrets.tf
│   ├── sg.tf
│   ├── sqs.tf
│   ├── ssm.tf
│   ├── variables.tf
│   └── worker.tf
├── .gitignore
└── README.md
```

The archive also contains `.git/`, which stores local Git metadata, history, refs and objects. It is not application infrastructure and does not need to be distributed separately. `.gitignore` excludes local Terraform state, plans, downloaded providers, variable files, Python caches, virtual environments and local environment files. Keep `.terraform.lock.hcl` in version control. Do not commit credentials or generated secret values.

### `app/`

| File | Responsibility |
|---|---|
| `Dockerfile` | Builds a shared Python 3.12 slim image; installs Flask, Gunicorn, boto3, psycopg and PyJWT; defaults to Gunicorn on 8080. |
| `app.py` | HTTP API, Cognito access-token validation, database connections, product listing, idempotent order creation and user-scoped order history. |
| `background_db.py` | Shared database connection helper for the dispatcher and worker; handles SIGTERM/SIGINT using a threading event. |
| `init_db.py` | One-off database bootstrap; creates tables, seed products, database users, passwords and grants. |
| `dispatcher.py` | Polls unsent outbox events, publishes them to SQS and marks them sent. |
| `worker.py` | Long-polls SQS, processes orders transactionally, deletes messages after successful commit. |

### `frontend/`

`index.html` contains the complete static UI: product cards, refresh button, sign-in, sign-out and profile buttons. It fetches `/api/products` without authentication, obtains public Cognito settings from `/auth-config.json`, and calls `/api/me` using a bearer access token. The auth configuration is generated by Terraform, not stored in the source folder. There is no Node.js build process, shopping cart, checkout UI or order-history UI; order endpoints are currently exercised directly through the API.

### `.github/workflows/`

`cloudshop-ci.yml` defines Python syntax validation, Docker image build and artifact transfer, ECR publication and Terraform operations. **In the uploaded version, apply is commented out and destroy is active. Do not run the workflow against infrastructure you intend to preserve.** See the CI/CD section for the required correction.

### `terraform/`

All `.tf` files form one root module; Terraform loads them together. The file split is by infrastructure responsibility, not independently deployable modules.

| File | Resources and purpose |
|---|---|
| `providers.tf` | AWS provider, Terraform version constraint, default project/environment tags |
| `backend.tf` | S3 remote state, `dev/terraform.tfstate`, encryption and S3 lockfile |
| `.terraform.lock.hcl` | Selected provider version and checksums |
| `variables.tf` | Region, naming, environment, VPC CIDR and required image inputs |
| `data.tf` | AWS account identity and managed CloudFront policies |
| `network.tf` | VPC, six subnets, two AZs, IGW, NAT/EIP and route tables |
| `sg.tf` | ALB, ECS and PostgreSQL security groups |
| `alb.tf` | Internet-facing ALB, HTTP listener and IP target group |
| `ecs.tf` | Cluster, API task definition, API service and log group |
| `rds.tf` | Private PostgreSQL instance and database subnet group |
| `secrets.tf` | Three application database secret containers |
| `ssm.tf` | Database host, port and name parameters |
| `iam.tf` | ECS execution role and separate API, init, dispatcher and worker task roles |
| `database-init.tf` | One-off database initialization task definition |
| `dispatcher.tf` | Dispatcher task definition, service and logs |
| `worker.tf` | Worker task definition, service and logs |
| `sqs.tf` | Orders queue, DLQ and redrive allow policy |
| `cloudfront.tf` | Distribution, origins, behaviors and OAC |
| `frontend.tf` | Private S3 bucket, encryption, bucket policy, HTML and generated auth config |
| `cognito.tf` | User pool, public app client and hosted domain |
| `outputs.tf` | URLs, subnet IDs, resource identifiers and queue URLs |

## Infrastructure deep dive

### Network and routing

The default region is `us-west-2`. The first two available AZs returned by AWS are selected dynamically.

| Tier | AZ1 CIDR | AZ2 CIDR | Route |
|---|---|---|---|
| Public | 10.20.1.0/24 | 10.20.2.0/24 | 0.0.0.0/0 to internet gateway |
| Application | 10.20.11.0/24 | 10.20.12.0/24 | 0.0.0.0/0 to NAT in AZ1 |
| Database | 10.20.21.0/24 | 10.20.22.0/24 | VPC-local only |

ECS tasks have no public IP addresses. They reach ECR, S3 image layers, Secrets Manager, Cognito JWKS, SQS and CloudWatch via NAT. The database is not publicly accessible. Subnet CIDRs are hard-coded in `network.tf`, so changing only `vpc_cidr` may make them invalid. A single NAT is a cost-saving design with an AZ dependency.

| Security group | Inbound | Outbound |
|---|---|---|
| ALB | TCP 80 from any IPv4 address | TCP 8080 to application subnet CIDRs |
| ECS (shared) | TCP 8080 from ALB SG | All IPv4 outbound |
| Database | TCP 5432 from ECS SG | No explicit outbound rule in configuration; stateful return traffic is allowed |

### ECS and load balancing

Each task uses Fargate Linux/X86_64, `awsvpc`, 256 CPU units (0.25 vCPU), 512 MiB memory and the same ECR image tag. The task command changes according to the workload.

| Workload | Default count | Command |
|---|---:|---|
| API | 2 | `gunicorn -b 0.0.0.0:8080 app:app` |
| Dispatcher | 1 | `python dispatcher.py` |
| Worker | 1 | `python worker.py` |
| Database init | On demand | `python init_db.py` |

The three services wait for steady state and enable the deployment circuit breaker with rollback. API grace period is 60 seconds; ALB health check is `/health`, interval 30 seconds, timeout 5 seconds, healthy threshold 2 and unhealthy threshold 3. The API's `/ready` separately checks PostgreSQL. Dispatcher and worker have a 60-second stop timeout and handle termination signals. There is no configured ECS autoscaling or background container health check.

### CloudFront and S3

CloudFront uses its default HTTPS certificate and `PriceClass_100`. The default behavior routes GET/HEAD to the encrypted, public-access-blocked S3 bucket via signed OAC requests. S3 permits reads only by the specified distribution. `/api/*` routes to the ALB, requires HTTPS from viewers, permits all seven common HTTP methods, disables caching, and forwards viewer headers except Host. The CloudFront-to-ALB origin protocol is HTTP. The frontend objects have a 60-second cache-control max-age, subject to the configured CloudFront policy.

### PostgreSQL, credentials and IAM

RDS uses `db.t4g.micro`, 20 GiB encrypted gp3 storage, database `cloudshop`, administrator `cloudshop_admin`, and an RDS-managed master secret. It is Single-AZ, with deletion protection disabled and final snapshot skipped.

Terraform creates secret containers named `cloudshop-dev/database/application`, `cloudshop-dev/database/dispatcher` and `cloudshop-dev/database/worker`. It does **not** create their values. `init_db.py` creates/reuses credentials and synchronizes PostgreSQL roles. Do not manually put unrelated usernames in these secrets.

SSM stores `/cloudshop/dev/db/host`, `/cloudshop/dev/db/port`, `/cloudshop/dev/db/name`. The API task definition reads parameter values at Terraform deployment time; the Python API does not fetch SSM at runtime.

| IAM role | AWS permissions |
|---|---|
| Execution | AWS managed ECS task execution policy for image pulls and logs |
| API task | Read application secret; SQS SendMessage permission exists but current API uses the outbox instead |
| Database init | Read RDS master secret; describe/read/write three application secrets |
| Dispatcher | Read dispatcher secret and send messages to orders queue |
| Worker | Read worker secret; receive/delete/change visibility/get attributes on orders queue |

CloudWatch logs are retained for seven days in `/ecs/cloudshop-dev-api`, `/ecs/cloudshop-dev-dispatcher`, and `/ecs/cloudshop-dev-worker`. Init logs use the API log group with prefix `database-init`.

### SQS

The standard orders queue has 60-second visibility timeout, 20-second long polling, four-day retention and SQS-managed encryption. Messages that repeatedly fail processing are redriven to the encrypted DLQ (14-day retention; maxReceiveCount 5). The DLQ allows redrive from the orders queue. Standard SQS can deliver duplicates; the worker is designed to tolerate them. DLQ arrival does not automatically set order status to `FAILED`.

## Application and database

The image installs dependencies directly in the Dockerfile (no separate requirements file). The API retrieves database credentials through boto3 and opens a psycopg connection per operation with TLS required, five-second connect timeout and five-second SQL statement timeout. Background connections use a ten-second statement timeout. No connection pool is implemented.

### Data model

```mermaid
erDiagram
    PRODUCTS ||--o{ ORDERS : referenced_by
    ORDERS ||--o| ORDER_OUTBOX : emits
    PRODUCTS {
        varchar product_id PK
        varchar name
        numeric price
    }
    ORDERS {
        uuid order_id PK
        text user_id
        uuid request_id
        varchar product_id FK
        integer quantity
        numeric unit_price
        varchar status
        timestamptz created_at
        timestamptz updated_at
    }
    ORDER_OUTBOX {
        uuid event_id PK
        uuid order_id FK
        timestamptz created_at
        timestamptz sent_at
    }
```

Orders have a unique `(user_id, request_id)` constraint and an index on `(user_id, created_at DESC)`. The outbox has a unique order reference. The init script seeds `P001` Keyboard (49.99), `P002` Mouse (24.99), and `P003` Monitor (199.99) using conflict-safe inserts. Status values allowed are `PENDING`, `COMPLETED`, `FAILED`; only the first two are actively assigned by the current order workflow.

| Database user | Explicit table grants |
|---|---|
| `cloudshop_app` | SELECT products; SELECT/INSERT orders; INSERT outbox |
| `cloudshop_dispatcher` | SELECT outbox; UPDATE only `sent_at` |
| `cloudshop_worker` | SELECT orders; UPDATE only `status`, `updated_at` |

### Runtime configuration

| Variable | Consumer |
|---|---|
| `AWS_REGION` | All Python workloads |
| `APP_ENV` | API (default dev) |
| `DB_HOST`, `DB_NAME` | All workloads |
| `DB_PORT` | API/background connections (default 5432) |
| `APP_SECRET_ARN` | API and init |
| `COGNITO_ISSUER`, `COGNITO_CLIENT_ID` | API JWT validation |
| `MASTER_SECRET_ARN`, `DISPATCHER_SECRET_ARN`, `WORKER_SECRET_ARN` | Init |
| `DB_SECRET_ARN` | Dispatcher/worker, each receives its own secret |
| `ORDERS_QUEUE_URL` | Dispatcher/worker; also passed to API but not used by current API code |

### API endpoints

| Method | Path | Authentication | Result |
|---|---|---|---|
| GET | `/` | No | API greeting, environment, container hostname (direct ALB) |
| GET | `/health` | No | 200 process liveness (direct ALB) |
| GET | `/ready` | No | 200 database reachable, 503 otherwise (direct ALB) |
| GET | `/api/products` or `/products` | No | Product list, 503 on DB error |
| GET | `/api/me` | Bearer access token | User subject and username |
| POST | `/api/orders` | Bearer access token | 201 new order or 200 identical retry |
| GET | `/api/orders` | Bearer access token | Latest 100 orders for the authenticated user |

Only `/api/*` routes to the ALB through CloudFront. Use the ALB output for `/health`, `/ready` and the API root. Do not send real credentials or access tokens through the direct HTTP ALB URL.

## Authentication

Cognito uses verified email sign-in, a 12-character minimum password with uppercase, lowercase, number and symbol, and verified-email recovery. The public app client has no secret, uses authorization code flow, scopes `openid email profile`, and the CloudFront root as callback/logout URL. Access and ID tokens last 60 minutes; refresh tokens last one day. The frontend does not implement automatic refresh.

```mermaid
sequenceDiagram
    participant B as Browser
    participant C as Cognito
    participant A as Flask API
    B->>B: Generate verifier, S256 challenge and state
    B->>C: Authorization request
    C-->>B: Redirect with code and state
    B->>B: Validate state
    B->>C: Exchange code + verifier
    C-->>B: Access token
    B->>B: Store token in sessionStorage
    B->>A: GET /api/me with Bearer token
    A->>C: Retrieve signing keys as needed
    A->>A: Verify RS256 signature, issuer, expiry, token_use and client_id
    A-->>B: User identity
```

The API requires an access token (not an ID token), validates required claims including `sub`, and returns 401 for missing/invalid/expired tokens or 503 when the signing-key service is unavailable. Audience verification is disabled in favor of explicit Cognito `client_id` validation. The authenticated subject identifies order ownership; client-supplied user IDs are not trusted.

## Order lifecycle

```mermaid
sequenceDiagram
    participant U as Client
    participant A as API
    participant P as PostgreSQL
    participant D as Dispatcher
    participant Q as SQS
    participant W as Worker
    U->>A: POST /api/orders with UUID request_id
    A->>P: Read price; insert order + outbox in one transaction
    P-->>A: Commit
    A-->>U: 201 PENDING (or 200 replay)
    D->>P: Lock unsent event, SKIP LOCKED
    D->>Q: Send event_id and order_id
    D->>P: Update sent_at and commit
    W->>Q: Receive message
    W->>P: Lock order and update PENDING to COMPLETED
    P-->>W: Commit
    W->>Q: Delete message
    U->>A: GET /api/orders
    A-->>U: COMPLETED
```

The API validates product ID length (1–20 after nonempty check), integer quantity 1–100, and UUID request ID. Price comes from PostgreSQL, not the request body. A repeated request with the same user, UUID, product and quantity returns the existing order; changing the product or quantity with the same UUID returns 409. A nonexistent product returns 404. The dispatcher locks one unsent event using `FOR UPDATE SKIP LOCKED`, waits two seconds when idle and five seconds after errors. A crash after SQS accepts a message but before the database commit can cause another publication. The worker locks the order, updates only pending orders, skips terminal orders and deletes the SQS message only after commit. Failures leave messages available for retry. This is at-least-once processing with an idempotent database transition, not exactly-once messaging. Completion simulates fulfillment; there is no actual payment or inventory integration.

## Deployment prerequisites

Use Git Bash, AWS CLI v2, Docker Desktop (running Linux containers), Terraform **1.10 or later within 1.x** (S3 `use_lockfile` requires newer Terraform than the declared 1.6 minimum), and an AWS account with suitable deployment permissions. Python 3.12 is useful for local syntax checks; `jq` is required by the workflow's secret import step and the shell examples below.

The S3 state bucket, ECR repository and GitHub OIDC deployment role are **external prerequisites**: none is provisioned by this Terraform root module. The state bucket is hard-coded to `cloudshop-remote-state` in `us-west-2`; S3 bucket names are globally unique, so edit `backend.tf` if you need a different bucket. Do not reuse a bucket or state key belonging to another project or account.

```bash
git clone https://github.com/vohra-org/cloudshop.git
cd cloudshop
aws --version
docker version
terraform version
aws sts get-caller-identity
```

**Before pushing any changes to main, disable the existing workflow or remove its active destroy step.** A normal documentation commit otherwise triggers the destructive workflow.

### 1. Bootstrap remote state and ECR

Run once in your intended account, skipping creation commands for resources you already own and intend to reuse. Enable versioning, encryption and public access protection on the state bucket. The example assumes the default AWS region and ECR repository name `cloudshop` (choose another name consistently if desired).

```bash
export AWS_REGION=us-west-2
export STATE_BUCKET=cloudshop-remote-state
export ECR_REPOSITORY=cloudshop
export AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)

aws s3api create-bucket --bucket "$STATE_BUCKET" \
  --region "$AWS_REGION" \
  --create-bucket-configuration LocationConstraint="$AWS_REGION"
aws s3api put-bucket-versioning --bucket "$STATE_BUCKET" \
  --versioning-configuration Status=Enabled
aws s3api put-public-access-block --bucket "$STATE_BUCKET" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-encryption --bucket "$STATE_BUCKET" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'

aws ecr create-repository --repository-name "$ECR_REPOSITORY" \
  --region "$AWS_REGION" --image-scanning-configuration scanOnPush=true
```

If you changed the bucket name, update `terraform/backend.tf` accordingly. The deployment identity needs S3 access to state and lock objects (including deletion of the lock), ECR push permissions, infrastructure provisioning permissions and `iam:PassRole` for ECS roles. Scope these to the deployment account and resources rather than relying on permanent administrator credentials.

### 2. Configure Terraform variables

| Variable | Default / required |
|---|---|
| `aws_region` | `us-west-2` |
| `project_name` | `cloudshop` |
| `environment` | `dev` |
| `vpc_cidr` | `10.20.0.0/16` |
| `ecr_repository_url` | Required; full ECR repository URI without tag |
| `image_tag` | Required; existing image tag |

The examples use shell environment variables so no local credential file is needed. Keep the default project/environment for the first deployment. Changing the environment requires changing the backend key and the hard-coded names in the workflow's secret import step as well.

## Manual deployment

This is the recommended first deployment procedure because the current CI workflow lacks a database initialization step. Execute from the repository root unless stated otherwise. Review every plan before applying it.

### 1. Build and publish the shared image

```bash
export TF_VAR_aws_region="$AWS_REGION"
export TF_VAR_ecr_repository_url="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/${ECR_REPOSITORY}"
export TF_VAR_image_tag=$(git rev-parse HEAD)

aws ecr get-login-password --region "$AWS_REGION" | \
  docker login --username AWS --password-stdin \
  "${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"

docker build --platform linux/amd64 -t "cloudshop:${TF_VAR_image_tag}" ./app
docker tag "cloudshop:${TF_VAR_image_tag}" \
  "${TF_VAR_ecr_repository_url}:${TF_VAR_image_tag}"
docker push "${TF_VAR_ecr_repository_url}:${TF_VAR_image_tag}"
```

The tag must exist before Fargate launches. The SHA tag identifies the source revision; commit intended application changes before building to avoid a misleading tag.

### 2. Initialize and provision infrastructure

```bash
cd terraform
terraform init
terraform fmt -check -recursive
terraform validate
terraform plan -out=tfplan
terraform show tfplan
terraform apply tfplan
terraform output
```

The checked-in workflow uses `terraform fmt` (rewrites files), whereas the recommended check above does not rewrite them. If the format check fails, run `terraform fmt -recursive` and review the changes.

On a fresh deployment, the API process can start before the database schema exists because `/health` is independent of PostgreSQL. Dispatcher and worker catch connection/processing failures and retry. A successful Terraform apply does **not** guarantee the application is ready. The database initializer is defined but is never automatically executed by Terraform. Run it immediately after provisioning. If service stabilization prevents a first apply, provision the init task and its networking/role dependencies first, execute it, then converge with a full plan; avoid treating targeted applies as the normal release workflow.

### 3. Execute the database initialization task

From `terraform/`, derive the cluster, subnet and security group from the deployed resources. This Git Bash example requires `jq` and the default names. The security group lookup is scoped to the VPC. Use the exact task definition revision created by the deployment, rather than assuming an unrelated latest revision.

```bash
export CLUSTER=$(terraform output -raw ecs_cluster_name)
export VPC_ID=$(terraform output -raw vpc_id)
export SUBNETS=$(terraform output -json application_subnet_ids | jq -r '[.az1,.az2] | join(",")')
export ECS_SG=$(aws ec2 describe-security-groups --region "$AWS_REGION" \
  --filters "Name=vpc-id,Values=$VPC_ID" "Name=group-name,Values=cloudshop-dev-ecs-sg" \
  --query 'SecurityGroups[0].GroupId' --output text)
export INIT_TASK_DEF=$(terraform state show -no-color aws_ecs_task_definition.database_init | \
  awk -F '"' '/^[[:space:]]*arn[[:space:]]*=/ {print $2; exit}')

aws ecs run-task --region "$AWS_REGION" --cluster "$CLUSTER" \
  --launch-type FARGATE --task-definition "$INIT_TASK_DEF" \
  --network-configuration "awsvpcConfiguration={subnets=[$SUBNETS],securityGroups=[$ECS_SG],assignPublicIp=DISABLED}" \
  --count 1 > init-task-result.json

jq '{tasks: [.tasks[].taskArn], failures}' init-task-result.json
export TASK_ARN=$(jq -er '.tasks[0].taskArn' init-task-result.json)
aws ecs wait tasks-stopped --region "$AWS_REGION" --cluster "$CLUSTER" --tasks "$TASK_ARN"
aws ecs describe-tasks --region "$AWS_REGION" --cluster "$CLUSTER" --tasks "$TASK_ARN" \
  --query 'tasks[0].{reason:stoppedReason,containers:containers[*].{name:name,exitCode:exitCode,reason:reason}}'
aws logs tail /ecs/cloudshop-dev-api --region "$AWS_REGION" --since 15m \
  --log-stream-name-prefix database-init
rm -f init-task-result.json
```

Check the ECS response for launch failures and require container exit code `0` plus `Database initialized successfully.` in CloudWatch before continuing. The init task creates tables, inserts seed products and creates/synchronizes the three database users. Its credential creation is designed to reuse existing secret values. Run initialization serially, never concurrently; `CREATE TABLE IF NOT EXISTS` is not a general schema migration mechanism.

Console alternative: ECS → Clusters → `cloudshop-dev-cluster` → Tasks → Run new task → Fargate → task family `cloudshop-dev-database-init` → select the deployed revision, VPC, private application subnets and ECS security group → disable public IP → Run task. Inspect the stopped task and logs.

### 4. Open the frontend and validate connectivity

```bash
export FRONTEND_URL=$(terraform output -raw frontend_url)
export ALB_URL=$(terraform output -raw application_url)
echo "$FRONTEND_URL"
curl -fsS "$ALB_URL/health"
curl -fsS "$ALB_URL/ready"
curl -fsS "$FRONTEND_URL/api/products"
curl -fsS "$FRONTEND_URL/auth-config.json"
```

Open `FRONTEND_URL` in a browser. The CloudFront distribution must finish deploying before reliable testing. The product list should show Keyboard, Mouse and Monitor. If updated frontend content remains cached, invalidate only the affected paths:

```bash
aws cloudfront create-invalidation \
  --distribution-id "$(terraform output -raw cloudfront_distribution_id)" \
  --paths / /index.html /auth-config.json
```

## GitHub Actions CI/CD

### Existing pipeline behavior

```mermaid
flowchart LR
    A[Push / PR / manual] --> B[Validate Python syntax]
    B --> C[Docker build and save]
    C --> D[Upload image artifact]
    D --> E{Main and not PR?}
    E -->|No| F[End after build]
    E -->|Yes| G[OIDC login and ECR push]
    G --> H[Terraform init, fmt, validate]
    H --> I[Restore/import existing secrets]
    I --> J[Terraform plan]
    J --> K[Current: destroy - auto approve]
```

| Job | Implementation |
|---|---|
| `validate-python` | Checks syntax of app.py, init_db.py, dispatcher.py and worker.py (not background_db.py). No unit tests run. |
| `build-image` | Builds `cloudshop:${GITHUB_SHA}`, saves to tar and uploads artifact `docker-build` for one day. |
| `publish-image` | Only main/non-PR; assumes AWS role via OIDC, logs into ECR, downloads/loads image, tags and pushes SHA, exports URI and repository URL. |
| `terraform-deploy` | Only main/non-PR; assumes AWS role, installs configured Terraform, initializes, formats, validates, reconciles secrets, plans and currently destroys. |

Triggers are push to main, pull request targeting main, and manual dispatch. PRs perform syntax and Docker build jobs only. Workflow-level permission is `contents: read`; AWS jobs additionally receive `id-token: write`. Concurrency protection is present only as commented YAML.

### Configure GitHub OIDC

Create or reuse an IAM OIDC provider for `https://token.actions.githubusercontent.com` with audience `sts.amazonaws.com`. Create an IAM deployment role with a trust policy restricting assumption to this repository's main branch. Substitute your real account number for `ACCOUNT_ID`:

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": {
      "Federated": "arn:aws:iam::ACCOUNT_ID:oidc-provider/token.actions.githubusercontent.com"
    },
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {
      "StringEquals": {
        "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
        "token.actions.githubusercontent.com:sub": "repo:vohra-org/cloudshop:ref:refs/heads/main"
      }
    }
  }]
}
```

Attach policies appropriate to ECR publication, Terraform state/locking, infrastructure provisioning, role passing and the workflow's `DescribeSecret`/`RestoreSecret` operations. This trust example applies to the current non-environment job configuration; if you add GitHub Environments, adjust the subject claim and enforce branch restrictions there.

In GitHub → Settings → Secrets and variables → Actions → Variables, create these **repository variables**, not static AWS access keys:

| Name | Example value |
|---|---|
| `AWS_ROLE_ARN` | `arn:aws:iam::ACCOUNT_ID:role/cloudshop-github-deploy` |
| `AWS_REGION` | `us-west-2` |
| `ECR_REPOSITORY` | `cloudshop` |
| `TERRAFORM_VERSION` | `1.10.5` (example compatible with S3 lockfile; select an approved supported 1.x release) |

The workflow passes `TF_VAR_ecr_repository_url` from the publish job and `TF_VAR_image_tag` from `github.sha`. Terraform's provider region defaults to us-west-2; if changing the GitHub region variable, explicitly pass `TF_VAR_aws_region` and reconcile the backend configuration too.

### Required correction before enabling deployment

**The checked-in workflow is destructive.** It comments out `terraform apply tfplan` and runs `terraform destroy --auto-approve` after planning. Replace those steps with a reviewed apply step (the following is a proposed change, not current behavior):

```yaml
      - name: Terraform Plan
        run: terraform plan -input=false -out=tfplan

      - name: Terraform Apply
        run: terraform apply -input=false tfplan
```

Add a protected deployment environment with approval, serialize infrastructure operations (including manual deployments), and keep destroy in a separate explicitly approved workflow. The role trust must match any environment configuration. For first deployment add a database-init execution and exit-code check or follow the manual procedure above. For later schema evolution, implement controlled migrations before switching services to incompatible code. Add an application smoke test after deployment; syntax checking alone does not test runtime behavior.

The existing reconciliation step lists Terraform state, describes each of the three fixed-name database secrets, restores secrets scheduled for deletion, and imports an existing ARN when it is not already tracked. It does not import ECR, VPC, RDS or arbitrary existing resources. If importing an existing secret, verify that its credentials belong to the intended database/environment. Never import another environment's resources blindly.

After correcting and reviewing the workflow, a normal release is:

```bash
git add .
git status
git diff --cached
git commit -m "Deploy CloudShop update"
git push origin main
```

Review the Actions job logs and confirm ECR SHA tag, ECS task definition revision, desired/running counts, CloudFront product response and database readiness. A rollback can be performed by applying a reviewed plan using a previous known-good image tag; schema compatibility must be checked first.

## Testing

### Static and build checks

From the repository root:

```bash
python -m py_compile app/app.py app/background_db.py app/init_db.py app/dispatcher.py app/worker.py
docker build --platform linux/amd64 -t cloudshop:test ./app
```

A plain `docker run` without AWS credentials, Cognito settings and reachable database is not a complete local test. No Docker Compose or local PostgreSQL/Cognito emulator is included. The following integration tests assume the AWS deployment above is running.

### Public API and authentication

Use the URL exported earlier (or recreate it from `terraform output -raw frontend_url` in the Terraform directory).

```bash
curl -i "$FRONTEND_URL/api/products"
curl -i "$FRONTEND_URL/api/me"  # Expected 401
```

Open the frontend and click Sign in. Register and verify an email through Cognito if needed, then sign in and select My profile. For a short-lived local API test, use the browser developer console on the CloudShop origin to inspect `sessionStorage.getItem('access_token')`. Treat this as a credential; never paste it into commits, screenshots, issue reports or shared logs. Read it interactively into Git Bash:

```bash
read -rsp 'Cognito access token: ' ACCESS_TOKEN; echo
curl -i "$FRONTEND_URL/api/me" -H "Authorization: Bearer $ACCESS_TOKEN"
```

### Create and inspect an order

```bash
REQUEST_ID=$(python -c 'import uuid; print(uuid.uuid4())')
ORDER_JSON=$(printf '{"product_id":"P001","quantity":2,"request_id":"%s"}' "$REQUEST_ID")

curl -i -X POST "$FRONTEND_URL/api/orders" \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H 'Content-Type: application/json' --data "$ORDER_JSON"

curl -i "$FRONTEND_URL/api/orders" \
  -H "Authorization: Bearer $ACCESS_TOKEN"
```

Expected: first POST returns HTTP 201, `created: true`, and `PENDING` with total `99.98`; subsequent GET should eventually show `COMPLETED` if the dispatcher and worker are functioning. Repeat the same POST with the same body to verify HTTP 200 and `created: false`. Repeat with quantity 3 and the same UUID to verify 409. Invalid quantities or UUIDs return 400. A separate signed-in user should not see this user's orders. Clear the token after testing:

```bash
unset ACCESS_TOKEN
```

### Observe ECS, queues and logs

```bash
aws ecs describe-services --region "$AWS_REGION" --cluster "$CLUSTER" \
  --services cloudshop-dev-api-service cloudshop-dev-dispatcher-service cloudshop-dev-worker-service \
  --query 'services[].{service:serviceName,desired:desiredCount,running:runningCount,pending:pendingCount,deployments:deployments[].rolloutState}'

aws logs tail /ecs/cloudshop-dev-api --region "$AWS_REGION" --since 15m
aws logs tail /ecs/cloudshop-dev-dispatcher --region "$AWS_REGION" --since 15m
aws logs tail /ecs/cloudshop-dev-worker --region "$AWS_REGION" --since 15m

aws sqs get-queue-attributes --region "$AWS_REGION" \
  --queue-url "$(terraform output -raw orders_queue_url)" \
  --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible
aws sqs get-queue-attributes --region "$AWS_REGION" \
  --queue-url "$(terraform output -raw orders_dlq_url)" \
  --attribute-names ApproximateNumberOfMessages
```

Run Terraform output commands from `terraform/`. Do not consume/delete live SQS messages merely to inspect them. For an isolated test environment, stopping the worker temporarily can demonstrate queue accumulation; restore it and confirm processing. Do not make unmanaged service changes in a shared environment without coordinating Terraform reconciliation.

## Troubleshooting

| Symptom | Likely cause / diagnostic |
|---|---|
| Terraform init fails | State bucket absent, wrong account/region, missing lock permissions or Terraform version too old for `use_lockfile`. |
| ECR push denied or image pull fails | Check repository existence, exact SHA tag, ECR access, execution role and NAT routes; confirm Linux/amd64 architecture. |
| ECS fails to stabilize | Inspect service events, stopped task reasons and CloudWatch logs; verify listener, target group and port 8080. |
| ALB healthy but product API returns 503 | `/health` only tests process liveness; check `/ready`, initialization exit code, secret versions, database grants and connectivity on 5432. |
| DB secret exists but has no current version | Run the one-off initialization task; Terraform creates only secret containers. |
| Secret already exists / pending deletion | Review the workflow reconciliation logic; restore/import only the intended project secrets into the correct state. |
| Frontend 403 | Verify CloudFront OAC, S3 bucket policy source ARN and object existence. |
| `/api/*` returns 502/503 | Check CloudFront API origin, ALB target health, API logs and PostgreSQL readiness. |
| Sign-in callback or token error | Check generated auth-config, exact HTTPS callback (including trailing slash), Cognito domain/client and PKCE state; clear stale session and sign in again. |
| 401 on authenticated endpoint | Use unexpired Cognito access token from correct pool/client, not ID token. |
| Orders stay PENDING | Inspect dispatcher outbox publication logs, SQS queue metrics, worker logs and credentials/grants; inspect DLQ. |
| Duplicate SQS events | Expected possibility in at-least-once delivery; worker should skip already-terminal orders. |
| Infrastructure disappeared after push | Inspect the current workflow's active Terraform destroy step; disable it immediately and assess recoverability before redeploying. |

## Security and production improvements

The repository demonstrates useful controls: private tasks and database, encrypted S3/RDS/SQS, scoped runtime task roles, separate DB users, parameterized SQL, Cognito JWT checks, OAuth PKCE, and GitHub OIDC. The following are **recommendations**, not implemented features:

- Restrict the internet-facing ALB to intended CloudFront traffic and use TLS to the origin with a suitable certificate/domain. Currently viewer HTTPS terminates at CloudFront and the origin is public HTTP.
- Use Multi-AZ RDS, explicit backup/PITR and retention policies, deletion protection and final snapshots; use resilient NAT per AZ or suitable VPC endpoints. The current setup prioritizes lab simplicity over availability.
- Replace `sslmode=require` with certificate-verifying PostgreSQL TLS where appropriate; split ECS security groups and remove unused API SQS permission.
- Configure automated secret rotation and coordinated database credentials, connection pooling and migration tooling. Limit secret access and do not log tokens.
- Add ECS autoscaling, resource alarms, ALB/CloudFront access logging, SQS backlog/age and DLQ alarms, structured metrics and alerting. CloudWatch log groups alone do not provide alerting.
- Add WAF/rate limiting, security headers, CSP, MFA as appropriate, dependency pinning, automated tests, container vulnerability scanning, SBOM and image signing. Current Docker dependencies are partly unpinned.
- Use a protected deploy environment, reviewed plans, release concurrency controls and explicit non-destructive CI behavior. Add database initialization and post-deployment health checks.
- Add outbox indexing/retention, DLQ recovery procedures and explicit failed-order reconciliation. Real commerce would require inventory, payment and fulfillment integration.

## Cleanup

AWS resources incur charges, notably NAT gateway, ALB, Fargate, RDS, CloudFront usage, logs, ECR storage and Secrets Manager. Review billing for your account and region.

**Destructive operation:** the configured RDS skips final snapshots and has deletion protection disabled. Destroy can permanently remove orders, users, database data and other managed resources. Back up anything needed and confirm the account, state key and environment before continuing. Disable the release workflow to avoid overlapping deployments.

From `terraform/`, with the same variables and credentials used to deploy:

```bash
aws sts get-caller-identity
terraform state list
terraform plan -destroy -out=destroy.tfplan
terraform show destroy.tfplan
# Run only after reviewing and explicitly deciding to delete this environment:
terraform apply destroy.tfplan
```

CloudFront deletion can take time. S3 may need extra objects removed if they were uploaded outside Terraform; do not empty a shared bucket indiscriminately. Secrets Manager may retain secrets in a scheduled-deletion window; the existing workflow handles restoring intended secrets on redeployment.

The bootstrap ECR repository, S3 state bucket and OIDC role/provider are outside the Terraform module and remain after destroy. Retain the state bucket until all relevant infrastructure is removed and recovery requirements are satisfied. Review remaining ECR images, state versions, IAM resources and billing separately; delete only resources dedicated to this lab that are no longer required.

## Verification and scope

This documentation was derived from the supplied repository snapshot, including every application, frontend, Terraform and workflow source file. Python syntax compilation of all five Python files succeeded during review. Terraform validation, Docker build, actual AWS deployment and integration tests were not executed; the commands above are a deployment guide, not evidence of a successful live deployment. No source code or infrastructure files were modified by this documentation review.
