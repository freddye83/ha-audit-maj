"""Constants for Audit MAJ."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "audit_maj"

CONF_AI_TASK_ENTITY: Final = "ai_task_entity"
CONF_CATEGORIES: Final = "categories"
CONF_DEPTH: Final = "depth"
CONF_NOTIFY: Final = "persistent_notification"

DEPTH_QUICK: Final = "quick"
DEPTH_DETAILED: Final = "detailed"

DEFAULT_AI_TASK_ENTITY: Final = "ai_task.google_ai_task"
DEFAULT_DEPTH: Final = DEPTH_DETAILED
DEFAULT_NOTIFY: Final = True

SERVICE_ANALYZE: Final = "analyser"
ATTR_CATEGORIES: Final = "categories"
ATTR_ENTITY_IDS: Final = "entity_ids"
ATTR_DEPTH: Final = "depth"

NOTIFICATION_ID: Final = "audit_maj_report"
# Failed audits get their own notification, so the last good report stays.
NOTIFICATION_FAILED_ID: Final = "audit_maj_failed"

AI_ATTEMPTS: Final = 3
AI_RETRY_DELAYS: Final = (10, 30)
RELEASE_NOTES_TIMEOUT: Final = 30

# Outcome of the last audit (sensor "Statut de l'audit").
STATUS_OK: Final = "ok"
STATUS_AI_FAILED: Final = "ai_failed"
STATUS_ERROR: Final = "error"
STATUSES: Final = [STATUS_OK, STATUS_AI_FAILED, STATUS_ERROR]
