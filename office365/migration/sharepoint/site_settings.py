"""Copy the web-scope site settings a client-side migration can carry.

Replaying a list's structure reproduces its columns, content types and views — never the
web that hosts them, so a migrated site would otherwise keep the *target* web's identity.
Two of that web's members are plain writable strings over REST and are what a user actually
sees (site header, search results, the site card), so they are copied rather than left
silently source-specific: ``Title`` and ``Description``.

Which members those are, and what an unset value compares as, is
:mod:`office365.sharepoint.webs.settings`'s to state. Writing them is the library's own
:meth:`Entity.update_properties <office365.sharepoint.entity.Entity.update_properties>` — one
change set, deferred until ``execute_query()``. So this module is left with what a *migration*
decides: the mode, which differences are worth sending, and how a copy reads in a report.

Only **differing** values are written: a blind MERGE of an already-matching setting is not
harmless (it bumps the web's metadata and, for some properties, re-triggers server-side side
effects), and it would make every re-run look like a change. The copy is therefore
idempotent by construction.

What this module deliberately does *not* carry is named instead of being implied away (in the
docs, and in the ``site_settings`` fidelity dimension's note):

* **branding** — master page, theme, ``SiteLogoUrl``, alternate CSS. Those are carried by
  :mod:`office365.migration.sharepoint.branding` instead, whose rules are different enough
  (path rebasing, assets that may not exist on the target) to keep it a separate concern.
* **site-collection and regional settings** — time zone, locale, quotas, sharing capability,
  hub association. REST exposes no working write path for them (setting a ``TimeZone`` id
  does not change the web's zone), so they are not attempted.

The mode vocabulary is the SPMT-flavoured string on
:attr:`~office365.migration.settings.MigrationSettings.migrate_site_settings`:
``PRESERVE_ALL_SETTINGS`` (copy the settings above) or ``NONE`` (leave the target web alone).
An unrecognized value raises rather than silently doing nothing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Dict, List, Optional

from office365.migration.sharepoint.site_address import web_url
from office365.runtime.client_request_exception import ClientRequestException, refusal
from office365.sharepoint.permissions import SiteLevel, site_access
from office365.sharepoint.webs.settings import WEB_SETTINGS, comparable

if TYPE_CHECKING:
    from office365.sharepoint.webs.web import Web

logger = logging.getLogger(__name__)

__all__ = [
    "SITE_SETTINGS_PRESERVE",
    "SITE_SETTINGS_SKIP",
    "WebSettingsReport",
    "apply_web_settings",
    "parse_site_settings_mode",
    "verify_web_settings",
]

#: Copy the web settings this module carries (the ``migrate_site_settings`` default).
SITE_SETTINGS_PRESERVE = "PRESERVE_ALL_SETTINGS"
#: Leave the target web's own settings untouched.
SITE_SETTINGS_SKIP = "NONE"

_MODES: Dict[str, bool] = {SITE_SETTINGS_PRESERVE: True, SITE_SETTINGS_SKIP: False}


def parse_site_settings_mode(mode: Optional[str]) -> bool:
    """Whether ``mode`` asks for the site settings to be copied.

    Args:
        mode: The ``migrate_site_settings`` value (``None`` means "not set", which
            preserves, matching the settings default).

    Returns:
        ``True`` to copy the carried settings, ``False`` to leave the target alone.

    Raises:
        ValueError: If the value is not one of the supported modes — a typo must
            not silently disable (or enable) the copy.
    """
    if mode is None:
        return True
    key = str(mode).strip().upper()
    if key not in _MODES:
        raise ValueError(f"unknown migrate_site_settings {mode!r}; expected one of {sorted(_MODES)}")
    return _MODES[key]


@dataclass
class WebSettingsReport:
    """What a web-settings copy wrote — empty ``applied`` when nothing differed.

    One change set lands whole or not at all, so a refusal leaves ``applied`` empty instead of
    listing the members that happened to survive: none did.
    """

    url: str
    applied: Dict[str, str] = field(default_factory=dict)
    refusal: str = ""

    @property
    def changed(self) -> bool:
        """Whether the copy wrote anything at all."""
        return bool(self.applied)

    def summary(self) -> str:
        """A one-line note for the session's warnings (empty when nothing happened)."""
        notes = []
        if self.applied:
            notes.append(f"site settings: copied {', '.join(sorted(self.applied))} onto {self.url}")
        if self.refusal:
            notes.append(f"site settings: {self.url} refused the copy: {self.refusal}")
        return "; ".join(notes)


@site_access(SiteLevel.READ)
def _read(web: "Web") -> Dict[str, str]:
    """The settings a web carries, in comparable form, from one GET projecting those members."""
    return comparable(web.select(list(WEB_SETTINGS)).get().execute_query().settings)


@site_access(SiteLevel.WRITE)
def apply_web_settings(source_web: "Web", target_web: "Web", *, preserve: bool = True) -> WebSettingsReport:
    """Copy the carried web settings from ``source_web`` onto ``target_web``.

    Reads both webs, then lets the target write the members that differ (one update), so a
    re-run is a no-op. A refusal is reported in the service's own words rather than raised: a
    web the caller may not retitle is an answer about the copy, not a broken run.

    Args:
        source_web: The source web to read the settings from.
        target_web: The target web to write them to.
        preserve: ``False`` leaves the target web untouched.
    """
    url = web_url(target_web)
    if not preserve:
        return WebSettingsReport(url=url)
    source = _read(source_web)
    current = _read(target_web)
    differing = {name: value for name, value in source.items() if current.get(name) != value}
    if not differing:
        return WebSettingsReport(url=url)
    try:
        target_web.update_properties(**differing).execute_query()
    except ClientRequestException as exc:
        report = WebSettingsReport(url=url, refusal=refusal(exc))
    else:
        report = WebSettingsReport(url=url, applied=differing)
    logger.info(report.summary())
    return report


def verify_web_settings(source_web: "Web", target_web: "Web") -> List[str]:
    """Reconcile the carried web settings (read-only; one finding per property).

    Args:
        source_web: The source web that was copied.
        target_web: The target web to check.
    """
    source = _read(source_web)
    target = _read(target_web)
    url = web_url(target_web)
    notes: List[str] = []
    for name in WEB_SETTINGS:
        if source.get(name) == target.get(name):
            continue
        notes.append(f"site settings: {url} {name} is {target.get(name)!r}, source has {source.get(name)!r}")
    return notes
