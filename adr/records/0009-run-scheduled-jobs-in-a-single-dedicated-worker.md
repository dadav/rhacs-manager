# 0009. Run scheduled jobs in a single dedicated worker

- Recorded: 2026-12-04
- Retrospective: yes
- Original decision date: unknown
- Supersedes: None

## Status

Accepted

## Context

The backend runs scheduled jobs with APScheduler inside the FastAPI process: escalation checks, notification and email digests, CVE alerts, subscription diffs, history snapshots, and similar work. Many of these jobs send email or create notifications, so running one twice produces duplicate messages and races on shared state. The in-process scheduler has no leader election or distributed lock. The API itself must scale to several replicas.

Alternatives as assessed at recording:

- Running the scheduler in every API replica: duplicates every job.
- Leader election or a distributed job lock: adds coordination machinery for a workload that fits in one process.
- Kubernetes CronJobs per job: splits the job definitions out of the application and multiplies deployment objects.

## Decision

- Scheduled jobs run in exactly one process: a dedicated single-replica `worker` Deployment that shares the backend image, secret, and database configuration.
- The scheduler is switched by the `SCHEDULER_ENABLED` setting. The worker Deployment sets it to `true` in its own `env:` block. The multi-replica `backend` Deployment sets it to `false` explicitly in its own `env:` block, so a value in the shared backend Secret can never enable it there.
- The worker replica count is not a free choice. At recording, the Deployment template uses `worker.replicaCount` directly, and the chart's generated values schema restricts that value to exactly `1`. There is no leader election, so correctness relies on that constraint and on one hub release per app database.
- The initial escalation check at startup runs only where the scheduler is enabled.
- Per-process read-only caches (ADR 0004, ADR 0007, ADR 0008) are not scheduler jobs; they run in every process because they send nothing.

## Consequences

- API replicas scale freely without duplicating background work.
- The worker is a single point of failure for scheduled work; while it restarts, jobs are delayed.
- Anyone bypassing the chart (or its values schema) could run two schedulers and cause duplicate emails; the restriction is a deployment rule, not a runtime guard.
- Local development runs API and scheduler in one process, because the setting defaults to enabled outside the chart.
- At recording, the worker Deployment sets no rollout strategy, so the Kubernetes default (`RollingUpdate`, one surge pod for a single replica, none unavailable) briefly runs the old and new worker pods side by side during a rollout. "Exactly one process" holds in steady state, not as an exactly-once guarantee for job runs during rollouts or restarts.

## References

- [backend/app/tasks/scheduler.py](../../backend/app/tasks/scheduler.py)
- [backend/app/main.py](../../backend/app/main.py) (lifespan)
- [backend/app/config.py](../../backend/app/config.py) (`scheduler_enabled`)
- [deploy/helm/rhacs-manager/templates/worker-deployment.yaml](../../deploy/helm/rhacs-manager/templates/worker-deployment.yaml)
- [Kubernetes Deployments: rolling update strategy defaults](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/)
- [deploy/helm/rhacs-manager/templates/backend-deployment.yaml](../../deploy/helm/rhacs-manager/templates/backend-deployment.yaml)
- [deploy/helm/rhacs-manager/values.yaml](../../deploy/helm/rhacs-manager/values.yaml) (`worker.replicaCount`)
- [deploy/helm/rhacs-manager/values.schema.json](../../deploy/helm/rhacs-manager/values.schema.json)
