"""Source→target identity maps for a migration.

A migration that recreates structure cannot assume the platform preserves the
identifiers read from the source: SharePoint Online assigns a **list content
type** a fresh ``StringId`` when it is recreated over REST, yet every list item
keeps carrying the *source* identifier in its ``ContentTypeId`` column. Writing
that identifier verbatim either fails or silently lands the item under the wrong
content type.

:class:`ContentTypeMap` records the source→target content-type identity (matched
by name — the only stable key across a REST recreate) so the item projection can
rewrite ``ContentTypeId`` before it is written. It is a plain dict of source id →
target id, so it stays JSON-friendly and can be persisted or rebuilt.

This is the first piece of the migration map layer. Other maps (list/field GUIDs
for cross-list lookups, a term-store map, a cross-tenant user map) are added when
they have a consumer: the same-tenant path needs none of them, because the term
store and user identities are tenant-wide.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, Iterable, Optional

if TYPE_CHECKING:
    from office365.sharepoint.contenttypes.collection import ContentTypeCollection
    from office365.sharepoint.contenttypes.content_type import ContentType

__all__ = ["ContentTypeMap"]

JsonObject = dict[str, Any]


@dataclass
class ContentTypeMap:
    """Source content-type identifier → target content-type identifier.

    Records only the identifiers that actually differ; a content type the target
    already exposes (or that is not recreated) is left out and :meth:`resolve`
    returns its source id unchanged.
    """

    entries: Dict[str, str] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.entries)

    def resolve(self, source_id: Optional[str]) -> Optional[str]:
        """The target identifier for ``source_id`` (unchanged when unmapped)."""
        if not source_id:
            return source_id
        return self.entries.get(source_id, source_id)

    def to_dict(self) -> Dict[str, Dict[str, str]]:
        """Return a JSON-friendly ``{"entries": {...}}`` dict."""
        return {"entries": dict(self.entries)}

    @classmethod
    def from_dict(cls, data: JsonObject) -> "ContentTypeMap":
        """Rebuild a map from :meth:`to_dict` output."""
        return cls(entries=dict(data.get("entries") or {}))

    @classmethod
    def build(cls, source: "Iterable[ContentType]", target: "ContentTypeCollection") -> "ContentTypeMap":
        """The identifiers a recreated content type answers to on the target.

        A content type is matched by **name**, the only key that survives a REST
        recreate: the server assigns a recreated list content type a fresh
        ``StringId``. Both sides are the library's own objects -- a captured
        :class:`~office365.sharepoint.contenttypes.content_type.ContentType` and
        the target list's
        :class:`~office365.sharepoint.contenttypes.collection.ContentTypeCollection`
        -- so nothing is duck-typed here: the collection answers the lookup from the
        content types it has already loaded (:attr:`ContentTypeCollection.ids_by_name`),
        and the content type answers with its own name and identifier.

        Only the identifiers that differ are recorded; a name the target does not expose
        (or exposes under the same identifier) is left out, so :meth:`resolve` returns
        the source identifier unchanged.
        """
        target_ids = target.ids_by_name
        entries: Dict[str, str] = {}
        for content_type in source:
            name, source_id = content_type.name, content_type.string_id
            if not name or not source_id:
                continue
            target_id = target_ids.get(name)
            if target_id is not None and target_id != source_id:
                entries[source_id] = target_id
        return cls(entries)
