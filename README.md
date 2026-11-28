# TaskForge

TaskForge is a Django application for creating and processing asynchronous jobs.
It uses Celery with Redis for background execution and Django models for durable
job, attempt, and log state.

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
- **Database:** the local settings use SQLite at `db.sqlite3`.
- **Task queue:** Redis is configured as both the Celery broker and result backend.
- **HTTP interface:** Django Admin is mounted at `/admin/`. Django REST Framework
  provides the authenticated job API under `/api/jobs/`.

## Workflow Implemented So Far

1. An authenticated API user submits a job through `POST /api/jobs/`.
2. The view validates the job type, JSON payload, priority, retry limit,
   idempotency key, and optional scheduled time.
3. `create_and_enqueue_job` returns an existing job unchanged when the user
   reuses an idempotency key. For a new submission, it creates the job and a
   `Job created` log inside one database transaction.
4. After the transaction commits, the service dispatches an ETA task to Celery
   when `scheduled_for` is in the future. Otherwise, the task is queued
   immediately with the configured job priority.
5. A Celery worker atomically claims a pending job and creates the next
   `JobAttempt`. Duplicate delivery is ignored when another worker has already
   claimed, completed, or cancelled the job.
6. The worker selects a handler by `job_type`: send email, generate PDF, process
   CSV, or generate thumbnail. Progress and errors are stored as `JobLog`
   records associated with the attempt.
7. A successful handler marks the attempt and job as succeeded and stores the
   JSON result.
8. A missing or invalid handler fails permanently. Unexpected or transient
   failures can retry automatically up to `max_retries`, with exponential
   backoff capped at 60 seconds. The job moves back to `PENDING` between retries.
9. The API can list and retrieve the user's jobs, filter lists by status or job
   type, cancel a pending job, or manually retry a failed job. Job detail
   responses include execution attempts and structured logs.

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

Job operations available through the HTTP API are:

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/jobs/` | List the authenticated user's jobs |
| `POST` | `/api/jobs/` | Create and enqueue a job |
| `GET` | `/api/jobs/{id}/` | Retrieve a job with attempts and logs |
| `POST` | `/api/jobs/{id}/cancel/` | Cancel a pending job |
| `POST` | `/api/jobs/{id}/retry/` | Manually retry a failed job |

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
and one task per worker prefetch. A scheduled-job sweep task is implemented, but no
periodic Celery Beat schedule is configured yet.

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
├── db.sqlite3          # Local development database
├── .env.example        # Example environment variables
└── manage.py
```

## Local Configuration

Copy the environment example and update secrets and service URLs as needed:

```bash
cp .env.example .env
set -a
source .env
set +a
```

The local settings read:

- `DJANGO_SETTINGS_MODULE=config.settings.local`
- `DJANGO_SECRET_KEY`
- `DJANGO_ALLOWED_HOSTS`
- `CELERY_BROKER_URL`
- `CELERY_RESULT_BACKEND`

Although `DATABASE_URL` is present in `.env.example`, local settings currently
use SQLite directly rather than parsing that variable.

## Running the Project

```bash
source .venv/bin/activate
python manage.py migrate
```

The job API is mounted at `/api/jobs/`. Run Redis and the application processes
in separate terminals. Redis must be available before starting the worker or
enqueueing jobs:

```bash
redis-server
```

```bash
# Terminal 2: Django application
source .venv/bin/activate
python manage.py runserver
```

```bash
# Terminal 3: Celery worker
source .venv/bin/activate
celery -A config worker -l info
```

