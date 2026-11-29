# TaskForge — Distributed Job Queue & Worker Orchestration Platform

**TaskForge** is a distributed background job processing and scheduling system built with **Django**, **Django REST Framework**, **Celery**, **Redis**, and **React**. It enforces durable job lifecycles, idempotent submissions, row-level concurrency locking, exponential-backoff retries, periodic beat scheduling, and real-time execution observability.

---

## Architecture

```text
React Monitoring Dashboard (Vite + React)
                 │  HTTP + Token Auth
                 ▼
       Django REST API (:8000)  ────────►  Relational DB (Job, JobAttempt, JobLog)
                 │                                          ▲
                 │  transaction.on_commit()                 │ select_for_update()
                 ▼                                          │
          Redis Broker (:6379)  ◄───────  Celery Beat   ────┘
                 │                      (sweep_due_scheduled_jobs)
                 ▼
          Celery Workers        ────────►  Task Handlers:
                                             • send_email
                                             • generate_pdf
                                             • process_csv
                                             • generate_thumbnail
```

## TaskForge

TaskForge is a Django and React application for creating and monitoring
asynchronous jobs. It uses Celery with Redis for background execution and Django
models for durable job, attempt, and log state.

## Current Architecture

```text
Python caller
  |
  v
Django job service
  | commit job + log               | enqueue after commit
  v                                v
Django database <--- updates --- Celery worker <--- consumes --- Redis broker
                                      |
                                      +--> stores task result --> Redis result backend
```

The job service writes the job to the database before dispatching its Celery task.
Workers read and update that same database while processing queued jobs. Redis is
the transport between the application and workers; the Django database remains the
source of truth for job state.

The main components are:

- **Django project:** `config/` contains project settings, URL routing, ASGI/WSGI
  entry points, and Celery configuration.
- **Accounts app:** `apps/accounts/` is registered for account and authentication
  functionality.
- **Jobs app:** `apps/jobs/` owns job creation, idempotency, retries, execution,
  and structured logging.
- **Frontend:** `frontend/` contains the Vite/React dashboard for authentication
  and job management.
- **Database:** the local settings use SQLite at `db.sqlite3`.
- **Task queue:** Redis is configured as both the Celery broker and result backend.
- **HTTP interface:** Django Admin is mounted at `/admin/`. Django REST Framework
  provides token-authenticated account and job APIs under `/api/auth/` and
  `/api/jobs/`.

## Workflow Implemented So Far

1. A user registers or signs in through the frontend or the account API. The API
   returns a token used for subsequent authenticated requests.
2. The user submits a job through the dashboard or `POST /api/jobs/`.
3. The view validates the job type, JSON payload, priority, retry limit,
   idempotency key, and optional scheduled time.
4. `create_and_enqueue_job` returns an existing job unchanged when the user
   reuses an idempotency key. For a new submission, it creates the job and a
   `Job created` log inside one database transaction.
5. After the transaction commits, the service dispatches an ETA task to Celery
   when `scheduled_for` is in the future. Otherwise, the task is queued
   immediately with the configured job priority.
6. A Celery worker atomically claims a pending job and creates the next
   `JobAttempt`. Duplicate delivery is ignored when another worker has already
   claimed, completed, or cancelled the job.
7. The worker selects a handler by `job_type`: send email, generate PDF, process
   CSV, or generate thumbnail. Progress and errors are stored as `JobLog`
   records associated with the attempt.
8. A successful handler marks the attempt and job as succeeded and stores the
   JSON result.
9. A missing or invalid handler fails permanently. Unexpected or transient
   failures can retry automatically up to `max_retries`, with exponential
   backoff capped at 60 seconds. The job moves back to `PENDING` between retries.
10. The API and dashboard can list and retrieve the user's jobs, filter lists by
   status or job type, cancel a pending job, or manually retry a failed job. Job detail
   responses include execution attempts and structured logs. The dashboard
   displays scheduled times in the browser's local timezone.

The lifecycle is:

```text
PENDING -> RUNNING -> SUCCEEDED
             |
             +-> PENDING (automatic retry)
             |
             +-> FAILED

PENDING -> CANCELLED
FAILED  -> PENDING -> RUNNING (manual retry)
```

Available HTTP API endpoints:

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/jobs/` | List the authenticated user's jobs |
| `POST` | `/api/jobs/` | Create and enqueue a job |
| `GET` | `/api/jobs/{id}/` | Retrieve a job with attempts and logs |
| `POST` | `/api/jobs/{id}/cancel/` | Cancel a pending job |
| `POST` | `/api/jobs/{id}/retry/` | Manually retry a failed job |
| `POST` | `/api/auth/register/` | Register and receive an auth token |
| `POST` | `/api/auth/login/` | Sign in and receive an auth token |
| `POST` | `/api/auth/logout/` | Revoke the current user's token |
| `GET` | `/api/auth/me/` | Retrieve the authenticated user's profile |

## Frontend Dashboard

The React dashboard supports registration and sign-in, job submission, status and
type filtering, job details, cancellation, and retrying failed jobs. The optional
**Schedule For** field uses the browser's local date and time, rejects past
times, and sends the selected time to the API in UTC. Scheduled times are shown
in the job list and job inspector.

The Vite development server runs on `http://localhost:5173`. Django's CORS
configuration allows this origin to call the API on port `8000`.

## Jobs Data Model

### `Job`

The `Job` model is the top-level unit of work:

- UUID primary key
- Owner: Django authentication user
- Supported types: send email, generate PDF, process CSV, and generate thumbnail
- JSON payload, optional result, and optional error data
- Priority: low (`1`), medium (`5`), or high (`9`)
- Status: pending, running, succeeded, failed, or cancelled
- Optional idempotency key and Celery task ID
- Retry and maximum retry counters
- Optional schedule time and lifecycle timestamps

Database constraints ensure that each user can have only one non-null
idempotency key for the same key value and that a job has a valid priority.
Indexes support lookup by user/status/time and status/scheduled time.

### `JobAttempt`

Every execution attempt is recorded independently with:

- Attempt number
- Worker hostname
- Running/succeeded/failed status
- Error type and message
- Start and finish timestamps

Each job can have at most one record for an attempt number.

### `JobLog`

Job execution logs are stored separately with an attempt number, log level
(`INFO`, `WARNING`, or `ERROR`), message, and timestamp.

## Background Processing

Celery is initialized in `config/celery.py` and task modules are discovered
automatically. `create_and_enqueue_job` stores each job in a database transaction
and dispatches it after commit. A worker claims the job, records each attempt, runs
the handler for its job type, and stores the outcome. Transient failures use bounded
retries with exponential backoff; non-retryable errors fail immediately.

Celery uses JSON serialization, late acknowledgments, worker-lost rejection, UTC,
and one task per worker prefetch. API-created future jobs are sent to Celery with
an ETA. Celery Beat also runs the scheduled-job sweep every 15 seconds to dispatch
pending jobs that have not yet been enqueued.

## Project Layout

```text
TaskForge/
├── apps/
│   ├── accounts/       # Account/auth application
│   └── jobs/           # Job, attempt, and log models and tasks
├── config/
│   ├── settings/
│   │   ├── base.py     # Shared Django, DRF, and Celery settings
│   │   └── local.py    # Local SQLite and Redis configuration
│   ├── celery.py       # Celery application setup
│   ├── urls.py         # Django URL routing
│   ├── asgi.py         # ASGI entry point
│   └── wsgi.py         # WSGI entry point
├── frontend/           # Vite/React dashboard
├── Dockerfile          # Django/Celery image
├── docker-compose.yml  # Redis, web, worker, and Beat services
├── requirements.txt    # Python dependencies
├── db.sqlite3          # Local development database
└── manage.py
```

## Local Configuration

Create a `.env` file with your local settings, then load it in each backend
terminal before starting Django or Celery:

```dotenv
DJANGO_SETTINGS_MODULE=config.settings.local
DJANGO_SECRET_KEY=replace-with-a-local-secret
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1
CELERY_BROKER_URL=redis://localhost:6379/0
CELERY_RESULT_BACKEND=redis://localhost:6379/1
```

Load the variables in a terminal with:

```bash
set -a
source .env
set +a
```

Local settings use SQLite directly; `DATABASE_URL` is not currently used.

## Running the Project

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

In the project root, run Redis in one terminal:

```bash
redis-server
```

In another terminal, load `.env`, activate the virtual environment, migrate the
database, and start Django:

```bash
set -a && source .env && set +a
source .venv/bin/activate
python manage.py migrate
python manage.py runserver
```

Start the Celery worker and Beat in separate terminals. Load `.env` and activate
the virtual environment in each:

```bash
set -a && source .env && set +a
source .venv/bin/activate
celery -A config worker -l info
```

```bash
set -a && source .env && set +a
source .venv/bin/activate
celery -A config beat -l info -S django
```

Run the frontend in another terminal:

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173` to use the dashboard.

Alternatively, start the backend, Redis, worker, and Beat with Docker Compose:

```bash
docker compose up --build
```

Docker Compose requires Docker Desktop to be running and a `.env` file in the
project root. Run the Vite frontend separately with `npm run dev` from `frontend/`.

### Docker Desktop file access on macOS

The Compose services bind-mount the project directory into their containers. If
startup fails with an error creating a mount under `/host_mnt/Users/...`, allow
Docker Desktop to access the project directory:

1. In Docker Desktop, open **Settings → Resources → File Sharing**.
2. Add the project directory (or its parent directory), then select **Apply &
   Restart**.
3. If macOS still denies access, allow Docker Desktop to access the Desktop
   folder in **System Settings → Privacy & Security → Files & Folders**.
4. Retry `docker compose up --build` from the project root.

Moving the project to a directory Docker Desktop can access, such as
`~/Projects/TaskForge`, is another option.


## Job Execution Flow

```mermaid
flowchart TD
    A["You click Enqueue Job"] --> B["React sends POST request"]
    B --> C["Django validates request"]
    C --> D["Service creates Job + JobLog"]
    D --> E["Database transaction commits"]
    E --> F["on_commit dispatches task"]
    F --> G["Redis stores task message"]
    G --> H["Celery worker consumes task"]
    H --> I["Job is claimed"]
    I --> J["JobAttempt is created"]
    J --> K["send_email handler executes"]
    K --> L["Result and status saved"]
    L --> M["Dashboard fetches updated data"]
```