"""Identity of the serving Agent Core worker."""

import os
from datetime import UTC, datetime

from app.core.config import settings
from app.core.version import current_version
from app.services.tooling.workspace.local_directory import local_directory_grant_key

STARTED_AT = datetime.now(UTC).isoformat()
BUILD = current_version()


def backend_status(_arguments=None):
    directory = "unconfigured"
    if settings.local_directory_config_file:
        directory = "ready" if local_directory_grant_key() else "unavailable"
    return {
        "pid": os.getpid(),
        "started_at": STARTED_AT,
        "version": BUILD["version"],
        "commit": BUILD["commit"],
        "directory_config": directory,
    }
