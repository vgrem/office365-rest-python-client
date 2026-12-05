"""The container settings a list's definition consists of, in the order a replay writes them.

A list's settings are the members :meth:`List.definition
<office365.sharepoint.lists.list.List.definition>` captures and a replay writes with
:meth:`Entity.update_properties <office365.sharepoint.entity.Entity.update_properties>`. ``SP.List``
declares each of them, and each says how it reads back (``@odata(compare=Compare(...))``) -- but
*which* of them a replay carries, in what order, and when one of them cannot be sent is a fact
about the set: a limit is written after the flag it exists under, a library-only setting is
skipped on a list, a setting that names columns waits for them. Those three are relations
between members, so they are stated once, as one table, and the containers below are
projections of it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

__all__ = [
    "LIBRARY_ONLY_SETTINGS",
    "SETTINGS",
    "SETTINGS_BY_NAME",
    "SETTING_ORDER",
    "VALIDATION_SETTINGS",
    "Setting",
]


@dataclass(frozen=True)
class Setting:
    """One setting in a definition, and what must hold before a replay may write it."""

    #: The member ``SP.List`` declares, under the name the service spells.
    name: str
    #: The flag this setting only exists under: the service refuses a limit whose versioning
    #: flavour is off rather than ignoring it, so a limit with the flag off is skipped instead.
    requires: Optional[str] = None
    #: Whether only a document library carries it: a plain list rejects it ("The list does not
    #: support minor versioning"), so it is neither captured nor replayed for one.
    library_only: bool = False
    #: Whether its value names columns, so it can only be written once those exist -- list
    #: validation, and the message that carries its verdict to the user.
    names_columns: bool = False


#: In the order the service accepts them: versioning before its limits, the moderation flag
#: before the policy that governs it, validation last because its formula names columns.
SETTINGS: Tuple[Setting, ...] = (
    Setting("EnableVersioning"),
    Setting("EnableMinorVersions", library_only=True),
    Setting("MajorVersionLimit", requires="EnableVersioning"),
    Setting("MajorWithMinorVersionsLimit", requires="EnableMinorVersions", library_only=True),
    Setting("ForceCheckout", library_only=True),
    Setting("EnableModeration"),
    Setting("DraftVersionVisibility"),
    Setting("EnableAttachments"),
    Setting("ReadSecurity"),
    Setting("WriteSecurity"),
    Setting("ValidationFormula", names_columns=True),
    Setting("ValidationMessage", names_columns=True),
)

#: The same rows, keyed by the name a caller holds.
SETTINGS_BY_NAME: Dict[str, Setting] = {setting.name: setting for setting in SETTINGS}

#: Every setting of a definition, in the order a replay writes them.
SETTING_ORDER: Tuple[str, ...] = tuple(setting.name for setting in SETTINGS)

#: The settings only a document library carries.
LIBRARY_ONLY_SETTINGS = frozenset(setting.name for setting in SETTINGS if setting.library_only)

#: The settings whose value names columns, written once those exist.
VALIDATION_SETTINGS: Tuple[str, ...] = tuple(setting.name for setting in SETTINGS if setting.names_columns)
