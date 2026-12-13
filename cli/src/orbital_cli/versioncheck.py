"""Does this CLI match the platform it talks to?

The CLI, and the agent skill it ships (`orbital skill`), describe one
release of the platform. Against another release an agent could be told
about a field or an endpoint the platform doesn't have, or miss a new one.
The same major and minor version is a match; a different patch is fine.

A mismatch is reported, never refused: the person may be about to upgrade
one side or the other.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass

from . import __version__
from .client import Client
from .errors import CliError

_RELEASE = re.compile(r"^v?(\d+)\.(\d+)")


def release(version: str) -> tuple[int, int] | None:
    """(major, minor) of a version string, None if it isn't one."""
    m = _RELEASE.match(version.strip())
    return (int(m[1]), int(m[2])) if m else None


@dataclass(frozen=True)
class VersionCheck:
    cli: str
    platform: str | None  # None: the platform couldn't be reached

    @property
    def match(self) -> bool | None:
        """True or False; None when there is nothing to compare with."""
        if self.platform is None:
            return None
        ours, theirs = release(self.cli), release(self.platform)
        if ours is None or theirs is None:
            return None
        return ours == theirs

    def to_dict(self) -> dict:
        return {"cli": self.cli, "platform": self.platform, "match": self.match}

    def warning(self) -> str | None:
        """What to tell the person on a mismatch, else None."""
        if self.match is not False:
            return None
        major, minor = release(self.platform or "") or (0, 0)
        return (
            f"warning: this CLI is {self.cli} but the platform is {self.platform}; "
            f"commands, the skill and its examples follow {self.cli}. "
            f"For the matching CLI: pipx install 'orbital-client=={major}.{minor}.*'"
        )


def platform_version(client: Client) -> str | None:
    """The platform's version from /healthz (public), None if unreachable."""
    with contextlib.suppress(CliError):
        version = client.get("/healthz").get("version")
        return str(version) if version else None
    return None


def check(client: Client) -> VersionCheck:
    return VersionCheck(cli=__version__, platform=platform_version(client))
