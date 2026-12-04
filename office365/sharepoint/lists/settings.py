"""The container settings a list's definition consists of, and how two of them compare.

A list's settings are the members :meth:`List.ensure_settings
<office365.sharepoint.lists.list.List.ensure_settings>` writes and :meth:`List.definition
<office365.sharepoint.lists.list.List.definition>` captures. They are a *definition* fact rather
than a member of the model -- ``SP.List`` declares them individually, and which of them a replay
carries is a choice this vocabulary states once, for both readers.
"""

from __future__ import annotations

from office365.sharepoint.fields.schema import formula_comparable

__all__ = [
    "LIBRARY_ONLY_SETTINGS",
    "SETTING_DEPENDS_ON",
    "SETTING_ORDER",
    "VALIDATION_SETTINGS",
    "comparable_setting",
]

#: The container settings a list's definition consists of, in the order the service accepts
#: them: versioning before its limits, not for tidiness but because a limit whose flag is
#: absent is refused outright ("Versioning must be enabled and the number of major versions
#: must be between 1 and 50000"). Each one is a member ``SP.List`` stamps ``DEFINITION``.
SETTING_ORDER = (
    "EnableVersioning",
    "EnableMinorVersions",
    "MajorVersionLimit",
    "MajorWithMinorVersionsLimit",
    "ForceCheckout",
    "EnableModeration",
    "DraftVersionVisibility",
    "EnableAttachments",
    "ReadSecurity",
    "WriteSecurity",
)

#: Settings only a document library carries: a plain list rejects them ("The list does not
#: support minor versioning"), so they are neither captured nor replayed for one.
LIBRARY_ONLY_SETTINGS = frozenset({"EnableMinorVersions", "MajorWithMinorVersionsLimit", "ForceCheckout"})

#: Settings whose value names columns, so they can only be written once those exist -- list
#: validation and the message that carries its verdict to the user.
VALIDATION_SETTINGS = ("ValidationFormula", "ValidationMessage")

#: A limit exists only while the versioning flavour it belongs to is on; the service refuses
#: the write rather than ignoring it, so a limit whose flag is off is skipped instead.
SETTING_DEPENDS_ON = {
    "MajorVersionLimit": "EnableVersioning",
    "MajorWithMinorVersionsLimit": "EnableMinorVersions",
}


def comparable_setting(name: str, value: object) -> object:
    """A setting value in the form its own read-back takes, so that the two compare equal.

    A list validation *formula* reads back re-spelled (whitespace, bracket style), which is why
    it is folded through :func:`~office365.sharepoint.fields.schema.formula_comparable`; the
    message beside it is prose and is compared as written. ``object`` in and out: a setting is
    captured from one list, handed to another and compared for equality, never computed with.
    """
    if name == "ValidationFormula" and value is not None:
        return formula_comparable(str(value))
    return value
