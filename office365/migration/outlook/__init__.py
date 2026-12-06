"""Outlook migration product: mailbox assessment, mail, calendar and contacts export/import.

Reuses the shared assessment model (containers, scans, reports, export); the
product-specific parts are the mailbox walker (:class:`MailboxAssessor`) with its
scanners (e.g. the ``MailFolders`` folder inventory), and the adapters.

An adapter is named by what it talks to and which way the data flows: ``Source``
reads and ``Target`` writes, as everywhere else in the migration layer. A live service
is named by the family it belongs to -- :class:`MailFolderSource`,
:class:`CalendarSource`, :class:`ContactSource` -- and a portable tree is named by the
artefact it holds, with ``Tree`` saying it is that tree: :class:`EmlTreeSource`,
:class:`IcsTreeSource`, :class:`VcfTreeSource`. So an export is
:class:`MailFolderSource` -> :class:`EmlTreeTarget` and the import back into a mailbox
is :class:`EmlTreeSource` -> :class:`MailFolderTarget`; calendar and contacts differ only
in the artefact.
"""

from office365.migration.outlook.adapters import MANIFEST_NAME, EmlTreeTarget, MailFolderSource
from office365.migration.outlook.assessor import MailboxAssessor
from office365.migration.outlook.calendar_adapters import (
    CalendarSource,
    CalendarTarget,
    IcsTreeSource,
    IcsTreeTarget,
)
from office365.migration.outlook.calendar_models import (
    EVENT_COLUMNS,
    CalendarExportOptions,
    CalendarImportOptions,
    EventRecord,
)
from office365.migration.outlook.contacts_adapters import (
    ContactSource,
    ContactTarget,
    VcfTreeSource,
    VcfTreeTarget,
)
from office365.migration.outlook.contacts_models import (
    CONTACT_COLUMNS,
    ContactExportOptions,
    ContactImportOptions,
    ContactRecord,
)
from office365.migration.outlook.eml_import import EmlTreeSource, MailFolderTarget
from office365.migration.outlook.models import (
    MAX_IMPORT_MIME_BYTES,
    MESSAGE_COLUMNS,
    MailExportOptions,
    MailImportOptions,
    MessageRecord,
    mime_digest,
)
from office365.migration.outlook.registry import OUTLOOK_SCANS, outlook_scan_pairs
from office365.migration.outlook.scanner import MailboxFolderRecord, MailboxFolderScan, MailFolderData, OutlookOptions

__all__ = [
    "CONTACT_COLUMNS",
    "EVENT_COLUMNS",
    "MESSAGE_COLUMNS",
    "MANIFEST_NAME",
    "MAX_IMPORT_MIME_BYTES",
    "OUTLOOK_SCANS",
    "CalendarExportOptions",
    "CalendarImportOptions",
    "CalendarSource",
    "CalendarTarget",
    "ContactExportOptions",
    "ContactImportOptions",
    "ContactRecord",
    "ContactSource",
    "ContactTarget",
    "EmlTreeSource",
    "EventRecord",
    "IcsTreeTarget",
    "IcsTreeSource",
    "MailExportOptions",
    "EmlTreeTarget",
    "MailFolderData",
    "MailFolderSource",
    "MailImportOptions",
    "MailboxAssessor",
    "MailboxFolderRecord",
    "MailboxFolderScan",
    "MailFolderTarget",
    "MessageRecord",
    "OutlookOptions",
    "VcfTreeTarget",
    "VcfTreeSource",
    "mime_digest",
    "outlook_scan_pairs",
]
