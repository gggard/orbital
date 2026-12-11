"""`GET /api/v1/platform`: what this platform offers apps.

The facts that differ from one installation to the next and that a client
needs before it writes an app's settings: the Python versions the admin
configured, how app URLs are formed, storage, resources, hibernation and the
git poll. An agent reads it before writing an orbital.toml
(docs/proposals/AGENT-SUPPORT.md §4.4); `orbital platform` prints it.
"""

from typing import Annotated

from fastapi import APIRouter, Depends

from .. import __version__
from ..config import Settings, get_settings
from ..models import AppType
from ..schemas import PlatformOut
from .security import User, get_current_user

router = APIRouter(prefix="/api/v1", tags=["platform"])


def _version_key(version: str) -> tuple[int, ...]:
    """Numeric order ("3.9" before "3.12"); a version that isn't dotted
    numbers sorts first."""
    try:
        return tuple(int(part) for part in version.split("."))
    except ValueError:
        return ()


@router.get("/platform", response_model=PlatformOut)
def platform(
    _user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
):
    return {
        "version": __version__,
        "app_types": [t.value for t in AppType],
        "python_versions": sorted(settings.python_versions, key=_version_key),
        "default_python_version": settings.default_python_version,
        "app_url_template": settings.app_url("{slug}"),
        "storage": {
            "enabled": settings.app_storage_enabled,
            "max_size": settings.app_storage_max_size,
        },
        "app_resources": {
            "cpu_request": settings.app_cpu_request,
            "cpu_limit": settings.app_cpu_limit,
            "memory_request": settings.app_mem_request,
            "memory_limit": settings.app_mem_limit,
        },
        "hibernation": {
            "default_seconds": settings.hibernation_timeout_seconds,
            "max_seconds": settings.hibernation_max_timeout_seconds,
        },
        "git_poll": {
            "default_interval_seconds": settings.git_poll_default_interval_seconds,
            "min_interval_seconds": settings.git_poll_min_interval_seconds,
        },
    }
