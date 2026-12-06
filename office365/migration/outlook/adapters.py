"""The adapter shapes every Outlook family shares, and the mail export on top of them.

Three families (mail, calendar, contacts) are three of the same job, so the parts that do
not differ are stated once:

* :class:`ServiceSource` — a Graph collection read once, with the handles kept beside the
  planned items, so a plan loaded from disk can still be read without a second pass;
* :class:`SidecarTreeTarget` — an export tree: one payload file plus one JSON sidecar per
  item, and an index rebuilt from the sidecars at ``commit()`` so a resumed run's manifest
  is complete.

What is left to a family is its record (:mod:`office365.migration.record`) and the
source/target that speak to its own collection. This module is where the mail ones live,
because the export tree's shape was written for mail first::

    from office365.migration import MigrationJob
    from office365.migration.outlook import MailExportOptions, MailExportTarget, MailFolderSource

    folder = client.me.mail_folders["inbox"].get().execute_query()
    job = MigrationJob(MailFolderSource(folder), MailExportTarget("./mailbox-export"))
    job.plan()
    job.run()
    print(job.verify().summary())

Export layout (the convention all three families share)::

    <root>/<folder>/<YYYY-MM-DD>_<subject-slug>_<id-digest>.eml   RFC 822 bytes
    <root>/<folder>/<same stem>.json                              sidecar record
    <root>/manifest.jsonl                                         one sidecar per line

The ``.eml`` is the portable artefact: it opens in Outlook, Thunderbird, macOS Mail, and
any IMAP server accepts it as an ``APPEND``. Everything MIME cannot carry (Graph ids, read
state, categories, conversation id) lives in the sidecar, which is also what a later import
reads to restore them.

Two honest limits: attachments ride **inside** the MIME payload (so they are not separate
manifest items), and the MIME body is fetched per message — the export does not batch those
reads (``Message.get_content`` is batchable since 3.3.0, so a reader that batches them is a
tuning step, not a redesign).
"""

from __future__ import annotations

import json
import os
from datetime import timezone
from pathlib import Path
from typing import Any, ClassVar, Dict, Generic, Iterable, List, Optional, Type, TypeVar

from office365.migration.adapters import DataSource, DataTarget, MigrationProgress, checksum
from office365.migration.base import MigrationItem
from office365.migration.outlook.fidelity import MAIL_EXPORT_DIMENSIONS
from office365.migration.outlook.models import MailExportOptions, MessageRecord
from office365.migration.record import Record, slug
from office365.outlook.mail.folders.folder import MailFolder
from office365.outlook.mail.messages.message import Message
from office365.permissions import require_permission
from office365.runtime.client_object import ClientObject
from office365.runtime.converters.scalars import parse_datetime
from office365.runtime.operations import emit_progress

#: The index file a target writes at ``commit()`` (one JSON record per line).
MANIFEST_NAME = "manifest.jsonl"

#: The sidecar beside each payload: the export writes ``<stem>.json`` next to ``<stem>.<suffix>``.
SIDECAR_SUFFIX = ".json"

#: The service object a source keeps beside each planned item.
_Handle = TypeVar("_Handle", bound="ClientObject")

#: The record type a tree holds, so a family's source answers its own record class.
_TreeRecord = TypeVar("_TreeRecord", bound=Record)


class ServiceSource(DataSource, Generic[_Handle]):
    """A Graph collection read once, as one item per object, each object's handle kept.

    A family names what only it can know: the record its objects become (``record``), the
    collection to read (``members``), the noun its tree is rooted at (``root``), and which
    objects it leaves out (``wanted``). Everything else is the same for a calendar's events
    and a mailbox's messages — one item per object, addressed by the folder it came from,
    its handle remembered, progress reported in the order the service returns them.

    ``metadata`` on an item is the record (JSON), so a plan loaded from disk carries no
    service objects; the handles live here and are rebuilt by one enumeration if the plan
    outlived the process.
    """

    #: The record family the objects become: it names the columns to ask for, the item type,
    #: the payload's suffix and the identity the tree keys an item by.
    record: ClassVar[Type[Record]]

    #: The noun the tree is rooted at when a caller names no root: ``mailbox``, ``calendar``.
    root: ClassVar[str] = ""

    #: The attribute of the object the collection hangs off that a reader sees as its name.
    display_attribute: ClassVar[str] = "display_name"

    #: The service object the collection hangs off, and the family's export options — every
    #: family's carries the same facts: the manifest root, what to recurse through, and the
    #: extra properties an export records so a round trip keeps them.
    _owner: Any
    _options: Any

    def __init__(self) -> None:
        self._handles: Dict[str, _Handle] = {}  # dest path -> service object
        self._enumerated = False

    def list_items(self, progress: MigrationProgress = None) -> List[MigrationItem]:
        """Every object below the one this source was opened on, in the service's order."""
        display = getattr(self._owner, self.display_attribute, None)
        path = self._options.root_name or slug(display) or self.root
        items: List[MigrationItem] = []
        self._walk(self._owner, path, display or path, items, progress)
        self._enumerated = True
        return items

    def members(self, owner: Any) -> Iterable[_Handle]:
        """The objects one owner holds, as a page-at-a-time collection to iterate."""
        raise NotImplementedError

    def wanted(self, member: _Handle) -> bool:
        """Whether this object belongs in the tree; a family that filters names why."""
        return True

    def children(self, owner: Any) -> Iterable[Any]:
        """The owners below this one: none for a calendar, a folder's subfolders for a mailbox."""
        return ()

    def _walk(
        self,
        owner: Any,
        path: str,
        display: str,
        items: List[MigrationItem],
        progress: MigrationProgress,
    ) -> None:
        """One item per wanted object of ``owner``, then the same for every child owner.

        Each child is addressed by the slug of its display name — or by its id when it has
        none — and displayed by its display name, because a reader navigates by name while
        the service answers by id.
        """
        for member in self.members(owner):
            if not self.wanted(member):
                continue
            item = self._item(member, path, display)
            self._remember(item, member)
            items.append(item)
            emit_progress(progress, done=len(items), stage="planning", items=[item])
        for child in self.children(owner):
            name = slug(getattr(child, "display_name", None)) or str(child.id)
            child_display = getattr(child, "display_name", None) or name
            self._walk(child, f"{path}/{name}", f"{display}/{child_display}", items, progress)

    def _item(self, member: _Handle, path: str, display: str) -> MigrationItem:
        """The planned item for one object: its record, addressed by the folder it sits in.

        The record owns every field of it — the destination path, the type, the stamps, the
        identity and the JSON an import replays — so what a family's ``_item`` used to copy
        by hand is one call. The size is the one thing it cannot know yet: an export whose
        payload is rendered on read leaves it at ``0`` for ``read()`` to fill.
        """
        return self.record.extract(
            member, path, display_path=display, extra_properties=self._options.extra_properties
        ).to_item()

    def _remember(self, item: MigrationItem, handle: _Handle) -> None:
        """Keep the object a planned item was read from."""
        self._handles[item.dest_path] = handle

    def _handle(self, item: MigrationItem) -> _Handle:
        """The service object for an item, enumerating once if the plan came from disk."""
        handle = self._handles.get(item.dest_path)
        if handle is None and not self._enumerated:
            self.list_items()
            handle = self._handles.get(item.dest_path)
        if handle is None:
            raise KeyError(f"{item.dest_path!r} was not enumerated by this source — re-plan the job")
        return handle


class FolderTreeSource(ServiceSource[_Handle]):
    """A source whose owner holds subfolders: each folder's objects, then each subfolder's.

    A mailbox and a contacts folder are this shape; a calendar is not. The one thing the
    shape adds is the recursion, and whether a family recurses at all is its own option.
    """

    def children(self, owner: Any) -> Iterable[Any]:
        if not self._options.include_subfolders:
            return ()
        return owner.child_folders.get().execute_query()


class MailFolderSource(FolderTreeSource[Message]):
    """Enumerates a Graph mail folder (recursively) as one item per message.

    Each item carries its record in ``metadata``, so the export's index is written from the
    manifest itself — no second pass over the mailbox.
    """

    #: A mailbox has none of the SharePoint dimensions; see ``outlook.fidelity``.
    fidelity_dimensions = MAIL_EXPORT_DIMENSIONS
    record = MessageRecord
    root = "mailbox"

    def __init__(self, folder: MailFolder, options: MailExportOptions | None = None) -> None:
        super().__init__()
        self._owner = folder
        self._options = options or MailExportOptions()

    def label(self) -> str:
        name = self._options.root_name or getattr(self._owner, "display_name", None) or self._owner.id
        return f"mail:{name}"

    def members(self, owner: MailFolder) -> Iterable[Message]:
        """The folder's messages, projected on the columns a ``MessageRecord`` reads."""
        return owner.messages.select(self.record.columns).get_all().execute_query()

    def wanted(self, member: Message) -> bool:
        """Whether a draft belongs in the tree; ``include_drafts`` says."""
        return self._options.include_drafts or not member.is_draft

    @require_permission(
        delegated=["Mail.Read"],
        application=["Mail.Read"],
        notes="Reads the message body ($value); resolving the folder it sits in needs the same grant",
    )
    def read(self, item: MigrationItem) -> bytes:
        """The message's RFC 822 bytes (``GET /messages/{id}/$value``)."""
        data = self._handle(item).get_content().execute_query().value
        item.size_bytes = len(data)
        return data

    def checksum(self, item: MigrationItem) -> str:
        return checksum(self.read(item))


class SidecarTreeTarget(DataTarget):
    """Writes an export tree: one payload file plus one JSON sidecar per item.

    The convention all three Outlook exports share — the payload is the portable artefact
    (MIME bytes, an ``.ics`` document, a vCard), the sidecar is the record an import
    replays, and ``commit()`` rebuilds the index from the sidecars so a resumed run's
    manifest is complete. A subclass names its :attr:`record` and nothing else.
    """

    #: The record type this tree holds: it names the payload's suffix and the sidecar key
    #: that points at it, so a family cannot add one and forget the other.
    record: ClassVar[Type[Record]]

    @property
    def content_suffix(self) -> str:
        """The payload file's extension (``.eml``, ``.ics``, ``.vcf``)."""
        return self.record.content_suffix

    @property
    def payload_key(self) -> str:
        """The sidecar key recording where the payload was written."""
        return self.record.payload_key()

    def __init__(self, root: str | Path, write_manifest: bool = True) -> None:
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)
        self._write_manifest = write_manifest

    @property
    def root(self) -> Path:
        return self._root

    def label(self) -> str:
        return str(self._root)

    def _path(self, item: MigrationItem) -> Path:
        return self._root / item.dest_path

    def _sidecar(self, item: MigrationItem) -> Path:
        return self._path(item).with_suffix(".json")

    def exists(self, item: MigrationItem) -> bool:
        return self._path(item).exists()

    def write(self, item: MigrationItem, payload: Any) -> None:
        path = self._path(item)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = payload if isinstance(payload, bytes) else bytes(payload)
        path.write_bytes(data)
        envelope = dict(item.metadata or {})
        envelope.setdefault(self.payload_key, item.dest_path)
        envelope.setdefault("source_id", item.source_id)
        envelope["size_bytes"] = len(data)
        self._sidecar(item).write_text(json.dumps(envelope, indent=2, default=str), encoding="utf-8")

    def list_paths(self) -> Iterable[str]:
        """Every payload file under the root (sidecars and the index are not content)."""
        pattern = f"*{self.content_suffix}"
        return (p.relative_to(self._root).as_posix() for p in sorted(self._root.rglob(pattern)))

    def checksum(self, item: MigrationItem) -> str:
        return checksum(self._path(item).read_bytes())

    def apply_timestamps(self, item: MigrationItem) -> None:
        """Stamp the payload file with the item's last-modified time (``preserve_timestamps``).

        An export tree has no per-item metadata the filesystem honours, so the file mtime
        is the only timestamp it can really preserve; the sidecar keeps the original values
        either way.
        """
        stamp = item.modified
        path = self._path(item)
        if not stamp or not path.exists():
            return
        parsed = parse_datetime(str(stamp))
        if parsed is None:
            return
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        seconds = parsed.timestamp()
        os.utime(path, (seconds, seconds))

    def read_metadata(self, item: MigrationItem) -> Optional[Dict[str, Any]]:
        """The sidecar record (what the export recorded about this item)."""
        sidecar = self._sidecar(item)
        return json.loads(sidecar.read_text(encoding="utf-8")) if sidecar.exists() else None

    def commit(self, options: Any = None) -> None:
        """Write ``manifest.jsonl`` — read back from the sidecars, so a resumed run's index is complete."""
        if not self._write_manifest:
            return
        records = []
        for sidecar in sorted(self._root.rglob("*.json")):
            records.append(json.loads(sidecar.read_text(encoding="utf-8")))
        lines = "".join(json.dumps(record, default=str) + "\n" for record in records)
        (self._root / MANIFEST_NAME).write_text(lines, encoding="utf-8")

    def close(self) -> None:
        pass


class SidecarTreeSource(DataSource, Generic[_TreeRecord]):
    """Reads an exported tree back: each payload file plus the JSON sidecar beside it.

    The mirror of :class:`SidecarTreeTarget`, and the reason the three import sources are
    one shape: a tree is a tree, and a record (:class:`Record`) already answers
    everything an item needs — its identity, its stamps, its payload's extension and what
    a verification compares. A subclass names its :attr:`record` and the notes that say
    why its sidecar cannot be omitted.
    """

    #: The record type this tree holds; it names the payload's suffix and the item type.
    record: Type[_TreeRecord]
    #: Whether a payload without a sidecar is an error. A calendar's or a contact's is: the
    #: document cannot carry what the sidecar does (Graph's recurrence object, the office
    #: fields and address components). A mailbox's is not — the RFC 822 bytes are complete
    #: on their own, so a bare ``.eml`` tree still imports, with no flags to replay.
    sidecar_required: ClassVar[bool] = True
    #: Why this family's sidecar is required, in one sentence, appended to the error.
    sidecar_note: ClassVar[str] = ""

    def __init__(self, root: str | Path, options: Any = None) -> None:
        self._root = Path(root)
        self._options = options or self.record.options_class()

    @property
    def root(self) -> Path:
        return self._root

    def label(self) -> str:
        return f"{self.record.content_suffix.lstrip('.')}:{self._root}"

    def list_items(self, progress: MigrationProgress = None) -> List[MigrationItem]:
        if not self._root.is_dir():
            raise FileNotFoundError(f"{self._root} is not a directory of exported {self.record.content_suffix} files")
        items: List[MigrationItem] = []
        for path in sorted(self._root.rglob(f"*{self.record.content_suffix}")):
            item = self._item(path)
            items.append(item)
            emit_progress(progress, done=len(items), stage="planning", items=[item])
        return items

    def _item(self, path: Path) -> MigrationItem:
        dest = path.relative_to(self._root).as_posix()
        envelope = self._sidecar(path)
        record = self.record.from_json(envelope)
        return MigrationItem(
            source_path=dest,
            dest_path=dest,
            size_bytes=path.stat().st_size,
            item_type=self.record.item_type,
            modified=record.modified,
            created=record.created,
            source_id=record.source_id,
            metadata=envelope or None,
        )

    def _sidecar(self, path: Path) -> Dict[str, Any]:
        """The sidecar beside a payload file, or an empty envelope when the family allows none."""
        sidecar = path.with_suffix(SIDECAR_SUFFIX)
        if not sidecar.exists():
            if self.sidecar_required:
                raise FileNotFoundError(f"{sidecar} is missing: {self.sidecar_note}")
            return {}
        return json.loads(sidecar.read_text(encoding="utf-8"))

    def _path(self, item: MigrationItem) -> Path:
        path = self._root / item.dest_path
        if self._root.resolve() not in path.resolve().parents:
            raise ValueError(f"{item.dest_path!r} escapes the export tree")
        return path

    def _record(self, item: MigrationItem) -> _TreeRecord:
        """The record a planned item's sidecar holds."""
        return self.record.from_json(self._sidecar(self._path(item)))

    def read(self, item: MigrationItem) -> bytes:
        """The payload file's bytes."""
        return self._path(item).read_bytes()

    def checksum(self, item: MigrationItem) -> str:
        """What a verification compares for this item — the record's own rule, not the bytes.

        A family whose document this package renders (``.ics``, ``.vcf``) is checkable by
        them; one whose artefact the service re-serializes (``.eml``) is not, and its
        record answers a digest of what the message says instead. The caller only asks.
        """
        return self._record(item).checksum(self.read(item), self._options)


class MailExportTarget(SidecarTreeTarget):
    """Writes a portable EML tree: one ``.eml`` plus one JSON sidecar per message."""

    fidelity_dimensions = MAIL_EXPORT_DIMENSIONS
    record = MessageRecord


def folder_chain(item: MigrationItem, record: Type[Record]) -> tuple[str, list[str]]:
    """The source directory of an item and the folder names to create under a target root.

    The export tree's first directory *is* the source folder the export started at, and a
    target folder plays that role on the way in — so it is dropped rather than recreated as
    a child of itself. Anything below it is a real subfolder, named from the display path
    the record carries (which keeps ``All Mail`` from coming back as ``All-Mail``); a
    display path that does not line up with the directories falls back to the directories,
    because a move must not silently lose a level.
    """
    directory, _, _ = item.dest_path.rpartition("/")
    segments = [segment for segment in directory.split("/") if segment][1:]
    names = [name for name in record.display_path_of(item.metadata or {}).split("/") if name]
    if len(names) == len(segments) + 1:  # the display path still carries the root
        names = names[1:]
    return directory, names if len(names) == len(segments) else segments


__all__ = [
    "MANIFEST_NAME",
    "SIDECAR_SUFFIX",
    "MailExportTarget",
    "MailFolderSource",
    "ServiceSource",
    "SidecarTreeSource",
    "SidecarTreeTarget",
]
