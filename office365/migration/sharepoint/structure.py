"""Capture and recreate a SharePoint list's *structure* (columns, content types, views).

A whole-site migration recreates each target list container, but content copied
into a list whose custom columns/content types/views do not exist yet has nowhere
to land. This module takes a **read-only, serializable snapshot** of a source
list's structure (:func:`capture_list_structure`) and can replay it onto a target
list (:func:`provision_list_structure`) before content is copied.

``capture_list_structure`` performs GETs only — it never writes. The snapshot is
a plain tree of dataclasses that round-trips through :meth:`ListStructure.to_dict`
/ :meth:`ListStructure.from_dict` (JSON-friendly), so a plan can be captured once
and replayed.

Scope, deliberately:

* **Fields** — user-defined list columns with their ``SchemaXml`` prepared for
  ``CreateFieldAsXml`` (see :meth:`~office365.sharepoint.fields.field.Field.schema_xml_for_copy`).
  Built-in/system columns and framework columns injected by SharePoint features
  (hidden, or not deletable) are skipped — a target list already has them. A
  **lookup** column's schema names the list it points at; replayed verbatim it
  would name the *source* list id, so it is repointed at the matching target list
  (or skipped with a warning when that list is not part of the migration).
* **Content types** — non-hidden content types with their ordered field links, kept
  to the columns the migration can actually recreate. A link to a framework column
  (``MediaService*``, ``MetaInfo``, ...) is not replayed — the column itself is
  hidden and server-provisioned — so comparing it would report a gap on every
  library the migration provisioned.
* **Views** — non-hidden, non-personal views with their ordered columns.
* **List settings** — the container's own policy (versioning and its limits,
  content approval and draft visibility, attachments, item-level read/write
  permissions, list validation, and on a library minor versions and required
  check-out), replayed per property so a setting the target list type cannot
  accept is reported (as a warning) instead of failing the list.

Replay is **per list**, because that is as far as REST reaches: a *site* column or
a *site* content type is a web-level definition, and ``FieldLinks`` refuses to
attach a column that is not reachable from the list (``Column '<name>' does not
exist``) while the server assigns content types their own identifiers. A list that
uses one still gets a list-scoped copy; :func:`compare_web_scope_structure` reports
the web-level definitions the target web therefore lacks, so the gap is named
instead of silent.

Provisioning is idempotent: with ``on_conflict="skip"`` (default) it only creates
what is missing, so a re-run is a no-op. The server assigns content type
identifiers, so content types are matched and recreated **by name** (their
``Id`` cannot be preserved over REST); field links are reconciled best-effort
and any column the server refuses to link is reported back to the caller.
Built-in columns the target list already provides are left alone rather than
sent as guaranteed link failures.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from dataclasses import field as dc_field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional, Set, Tuple

from office365.migration.map import ContentTypeMap
from office365.runtime.client_request_exception import ClientRequestException, refusal
from office365.runtime.converters.scalars import normalize_guid
from office365.runtime.schema import TypeSchema
from office365.runtime.types.odata_property import DEFINITION, PROVENANCE
from office365.sharepoint.contenttypes.content_type import is_custom_content_type_id
from office365.sharepoint.fields.field import (
    LOOKUP_FIELD_TYPES,
    Field,
    is_external_data_column,
    is_multi_valued_column,
    is_taxonomy_column,
    schema_property,
)
from office365.sharepoint.fields.schema import (
    CONTAINER_ATTRIBUTES,
    SERVER_ASSIGNED_ATTRIBUTES,
    FieldSchema,
)
from office365.sharepoint.lists.base_type import is_document_library
from office365.sharepoint.lists.list import (
    LIBRARY_ONLY_SETTINGS,
    SETTING_ORDER,
    VALIDATION_SETTINGS,
)
from office365.sharepoint.permissions import SiteLevel, site_access

if TYPE_CHECKING:
    from office365.sharepoint.client_context import ClientContext
    from office365.sharepoint.contenttypes.content_type import ContentType
    from office365.sharepoint.contenttypes.fieldlinks.field_link import FieldLink
    from office365.sharepoint.lists.list import List as SPList
    from office365.sharepoint.views.view import View
    from office365.sharepoint.webs.web import Web

#: A definition or a report as the snapshot file holds it: the names its own ``from_dict`` reads,
#: and only what ``json`` can write. The mapping is anonymous on purpose -- the reader is the one
#: place that knows which name is which field, and the dataclass is the shape -- so this names
#: "a JSON object", not "a bag of anything".
JsonObject = dict[str, Any]

logger = logging.getLogger(__name__)

__all__ = [
    "ContentTypeDefinition",
    "FieldDefinition",
    "ListStructure",
    "SCHEMA_ATTRIBUTE_NOISE",
    "STRUCTURE_SUFFIX",
    "ViewDefinition",
    "WebScopeProvisionReport",
    "WebScopeStructure",
    "capture_list_structure",
    "compare_web_scope_structure",
    "load_list_structure",
    "provision_list_structure",
    "provision_web_scope_columns",
    "rewrite_lookup_schema",
    "save_list_structure",
    "web_scope_note",
]

#: Suffix of a structure sidecar (``Documents.structure.json``) — what
#: ``capture_structure.py`` writes and a bundle import reads back.
STRUCTURE_SUFFIX = ".structure.json"

#: Field properties requested per column, and nothing else: the two roles a column's members
#: play — what it *is* (the ``definition`` facet) and where it came from (the ``provenance``
#: facet, which is also what :attr:`~office365.sharepoint.fields.field.Field.is_user_defined`
#: decides on, here and at web scope alike). Both roles are declared on the members
#: themselves, so a raw name here cannot go stale. ``AllowMultipleValues`` is the one name
#: ``SP.Field`` does not declare (it is on ``SP.FieldLookup``) and the one classification the
#: schema cannot answer — see :attr:`~office365.sharepoint.fields.field.Field.is_multi_valued`.
_FIELD_SELECT = [
    *TypeSchema.of(Field).columns_of_facet(DEFINITION),
    *TypeSchema.of(Field).columns_of_facet(PROVENANCE),
    "AllowMultipleValues",
]

#: ``SchemaXml`` attributes a faithful re-create legitimately changes: the ones that
#: name a container (:data:`~office365.sharepoint.fields.schema.CONTAINER_ATTRIBUTES`)
#: and the ones the service assigns when it stores a definition
#: (:data:`~office365.sharepoint.fields.schema.SERVER_ASSIGNED_ATTRIBUTES`). Everything
#: else — type, required/indexed/unique flags, length, format, rich text, choice list,
#: default, formula, validation — must reproduce. Which attributes those two families
#: hold is what SharePoint means, so the library names them; that a faithful copy may
#: differ on them is this module's verdict, so the composition is here.
SCHEMA_ATTRIBUTE_NOISE = CONTAINER_ATTRIBUTES | SERVER_ASSIGNED_ATTRIBUTES


@dataclass
class FieldDefinition:
    """A single list column, ready to recreate via ``CreateFieldAsXml``.

    Six facts, three kinds of them: the name the column answers to, the schema that *is* the
    column's definition, and the three things the schema does not hold — the type string and
    the multi-valued flag a taxonomy column is classified by, and the formatting the target
    has to be told separately. Everything else about a column (``Required``, ``Hidden``,
    ``Group``, ``Description``, ``ReadOnlyField``, the choice list, the formula) is an
    attribute of ``SchemaXml``, so storing it again here would be a second spelling of the
    same document — and one that goes stale the moment the schema is rewritten.
    """

    internal_name: str
    schema_xml: Optional[str] = None
    type_as_string: Optional[str] = None
    allow_multiple_values: Optional[bool] = None
    custom_formatter: Optional[str] = None
    client_side_component_id: Optional[str] = None

    def to_dict(self) -> JsonObject:
        """The snapshot's JSON form."""
        return asdict(self)

    @classmethod
    def from_field(cls, field: Field) -> "FieldDefinition":
        """The definition of a live column.

        The schema is taken as a *copy*: ``SchemaXml`` names the site that defined the
        column (``SourceID``) and the version it was written at, neither of which belongs
        to the column recreated on a target.

        ``AllowMultipleValues`` is read off the row because ``SP.Field`` does not declare
        it — ``SP.FieldLookup`` does, and a column of another type answers nothing.
        """
        return cls(
            internal_name=field.internal_name or "",
            schema_xml=field.schema_xml_for_copy(),
            type_as_string=field.type_as_string,
            allow_multiple_values=field.properties.get("AllowMultipleValues"),
            custom_formatter=field.custom_formatter,
            client_side_component_id=field.client_side_component_id,
        )

    @classmethod
    def from_dict(cls, data: JsonObject) -> "FieldDefinition":
        return cls(
            internal_name=data.get("internal_name", ""),
            schema_xml=data.get("schema_xml"),
            type_as_string=data.get("type_as_string"),
            allow_multiple_values=data.get("allow_multiple_values"),
            custom_formatter=data.get("custom_formatter"),
            client_side_component_id=data.get("client_side_component_id"),
        )

    @property
    def is_external_data(self) -> bool:
        """Whether the column reads its values from an external (BCS) source."""
        return is_external_data_column(self.type_as_string, self.schema_xml)

    @property
    def is_taxonomy(self) -> bool:
        """Whether the column is Managed Metadata (bound to a term set)."""
        return is_taxonomy_column(self.type_as_string, self.schema_xml)


@dataclass
class ContentTypeDefinition:
    """A content type bound to the list, with its field links in display order."""

    string_id: str
    name: Optional[str] = None
    group: Optional[str] = None
    description: Optional[str] = None
    hidden: Optional[bool] = None
    sealed: Optional[bool] = None
    read_only: Optional[bool] = None
    field_internal_names: List[str] = dc_field(default_factory=list)

    def to_dict(self) -> JsonObject:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: JsonObject) -> "ContentTypeDefinition":
        return cls(
            string_id=data.get("string_id", ""),
            name=data.get("name"),
            group=data.get("group"),
            description=data.get("description"),
            hidden=data.get("hidden"),
            sealed=data.get("sealed"),
            read_only=data.get("read_only"),
            field_internal_names=list(data.get("field_internal_names") or []),
        )

    @classmethod
    def from_content_type(
        cls, content_type: "ContentType", links: Iterable["FieldLink"], replayable: Optional[set[str]] = None
    ) -> "ContentTypeDefinition":
        """The definition of a live content type, with the links this migration can replay.

        ``replayable`` is the set of internal names the snapshot can recreate on another list.
        A link naming anything else (a built-in column, a server-provisioned framework column
        such as ``MediaServiceMetadata``) is dropped: the column is not provisioned either, so
        keeping the link would make every provisioned library report a field link it was never
        going to have.
        """
        names = [name for name in (link.field_internal_name for link in links) if name]
        if replayable is not None:
            dropped = [name for name in names if name not in replayable]
            if dropped:
                logger.debug(
                    "content type %r: %d field link(s) name a column the migration cannot recreate: %s",
                    content_type.name,
                    len(dropped),
                    ", ".join(sorted(dropped)),
                )
            names = [name for name in names if name in replayable]
        return cls(
            string_id=content_type.string_id or "",
            name=content_type.name,
            group=content_type.group,
            description=content_type.description,
            hidden=content_type.hidden,
            sealed=content_type.sealed,
            read_only=content_type.read_only,
            field_internal_names=names,
        )

    @property
    def is_custom(self) -> bool:
        """Whether the definition is site-defined rather than one SharePoint ships."""
        return is_custom_content_type_id(self.string_id)


@dataclass
class ViewDefinition:
    """A list view, with its columns in display order."""

    title: str
    view_type: Optional[str] = None
    row_limit: Optional[int] = None
    paged: Optional[bool] = None
    hidden: Optional[bool] = None
    default_view: Optional[bool] = None
    personal_view: Optional[bool] = None
    view_query: Optional[str] = None
    field_internal_names: List[str] = dc_field(default_factory=list)
    custom_formatter: Optional[str] = None

    def to_dict(self) -> JsonObject:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: JsonObject) -> "ViewDefinition":
        return cls(
            title=data.get("title", ""),
            view_type=data.get("view_type"),
            row_limit=data.get("row_limit"),
            paged=data.get("paged"),
            hidden=data.get("hidden"),
            default_view=data.get("default_view"),
            personal_view=data.get("personal_view"),
            view_query=data.get("view_query"),
            field_internal_names=list(data.get("field_internal_names") or []),
            custom_formatter=data.get("custom_formatter"),
        )

    @classmethod
    def from_view(cls, view: "View", field_names: Iterable[str]) -> "ViewDefinition":
        """The definition of a live view, given its column names in display order."""
        return cls(
            title=view.title or "",
            view_type=view.view_type,
            row_limit=view.row_limit,
            paged=view.paged,
            hidden=view.hidden,
            default_view=view.default_view,
            personal_view=view.personal_view,
            view_query=view.view_query,
            field_internal_names=[name for name in field_names if name],
            custom_formatter=view.custom_formatter,
        )


@dataclass
class ListStructure:
    """A serializable snapshot of a list's container metadata and structure."""

    title: Optional[str] = None
    base_template: Optional[int] = None
    base_type: Optional[int] = None
    description: Optional[str] = None
    content_types_enabled: Optional[bool] = None
    settings: Dict[str, object] = dc_field(default_factory=dict)
    fields: List[FieldDefinition] = dc_field(default_factory=list)
    content_types: List[ContentTypeDefinition] = dc_field(default_factory=list)
    views: List[ViewDefinition] = dc_field(default_factory=list)

    @property
    def is_document_library(self) -> bool:
        """Whether the captured list is a document library, read off its ``BaseType``."""
        return is_document_library(self.base_type)

    def to_dict(self) -> JsonObject:
        """Return a JSON-friendly dict (nested dataclasses are expanded).

        Every member of every definition is a JSON scalar, so ``asdict`` is the whole walk.
        """
        data = asdict(self)
        data["fields"] = [item.to_dict() for item in self.fields]
        return data

    @classmethod
    def from_dict(cls, data: JsonObject) -> "ListStructure":
        """Rebuild a snapshot from :meth:`to_dict` output (unknown keys ignored)."""
        return cls(
            title=data.get("title"),
            base_template=data.get("base_template"),
            base_type=data.get("base_type"),
            description=data.get("description"),
            content_types_enabled=data.get("content_types_enabled"),
            settings=dict(data.get("settings") or {}),
            fields=[FieldDefinition.from_dict(item) for item in data.get("fields") or []],
            content_types=[ContentTypeDefinition.from_dict(item) for item in data.get("content_types") or []],
            views=[ViewDefinition.from_dict(item) for item in data.get("views") or []],
        )


def save_list_structure(structure: ListStructure, path: str | Path) -> Path:
    """Write a snapshot as JSON — the structure sidecar of an export bundle.

    The file is exactly :meth:`ListStructure.to_dict`, so a snapshot captured by
    ``capture_structure.py`` loads back unchanged and one written here opens there.
    Nothing is versioned: :meth:`ListStructure.from_dict` ignores keys it does not
    know, so a newer snapshot still loads in an older reader.

    The sidecar belongs **next to** the exported content, not inside it — a files
    source copies every file it finds, so a ``structure.json`` inside the tree would
    be migrated as content.

    Args:
        structure: The snapshot to write.
        path: Destination file (parent directories are created).

    Returns:
        The path written.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(structure.to_dict(), indent=2), encoding="utf-8")
    return target


def load_list_structure(path: str | Path) -> ListStructure:
    """Read a snapshot written by :func:`save_list_structure` (or by hand).

    Args:
        path: The JSON sidecar to read.

    Returns:
        The snapshot, ready for :func:`provision_list_structure`.

    Raises:
        ValueError: The file's top level is not a JSON object.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(
            f"{str(path)!r} is not a list-structure snapshot: the top level is a JSON "
            f"{type(data).__name__}, not an object"
        )
    return ListStructure.from_dict(data)


@site_access(SiteLevel.READ)
def capture_list_structure(sp_list: SPList) -> ListStructure:
    """Read a SharePoint list's structure into a :class:`ListStructure` snapshot.

    Issues only GET requests. Loads the list's scalar properties, its columns,
    the non-hidden content types (with their field links), and the non-hidden
    views (with their columns).

    Args:
        sp_list: A ``List`` (possibly not yet loaded); it is loaded in place.

    Returns:
        A fully-populated, serializable snapshot.
    """
    sp_list.ensure_properties(["Title", "BaseTemplate", "BaseType", "Description", "ContentTypesEnabled"])
    # Container settings (versioning, content approval, attachments, item-level
    # permissions, validation) travel with the columns: a target list created from
    # its template alone keeps the template defaults, so a moderated or
    # version-limited source would lose that policy.
    setting_names = [*SETTING_ORDER, *VALIDATION_SETTINGS]
    sp_list.ensure_properties(setting_names).execute_query()

    # Minor versions, their limit and required check-out exist only on document libraries, so
    # they are captured only where they can be replayed.
    library_only = set() if sp_list.is_document_library else LIBRARY_ONLY_SETTINGS

    structure = ListStructure(
        title=sp_list.title,
        base_template=sp_list.base_template,
        base_type=sp_list.base_type,
        description=sp_list.description,
        content_types_enabled=sp_list.content_types_enabled,
        settings={
            name: value
            for name in setting_names
            if name not in library_only and (value := sp_list.properties.get(name)) is not None
        },
    )

    loaded_fields = sp_list.fields.select(list(_FIELD_SELECT)).get().execute_query()
    structure.fields = [FieldDefinition.from_field(field) for field in loaded_fields if field.is_user_defined]
    replayable = {field.internal_name for field in structure.fields if field.internal_name}

    for content_type in sp_list.content_types.get().execute_query():
        if not _is_capturable_content_type(content_type):
            continue
        links = content_type.field_links.get().execute_query()
        structure.content_types.append(ContentTypeDefinition.from_content_type(content_type, links, replayable))

    for view in sp_list.views.get().execute_query():
        if view.hidden or view.personal_view:
            continue
        field_names = list(view.view_fields.get().execute_query())
        structure.views.append(ViewDefinition.from_view(view, field_names))

    return structure


def _is_capturable_content_type(content_type: ContentType) -> bool:
    """Content types that carry useful, recreatable structure (non-hidden, identified)."""
    return bool(content_type.string_id) and not content_type.hidden


def rewrite_lookup_schema(
    schema_xml: Optional[str], list_id_map: Dict[str, str] | None
) -> tuple[Optional[str], Optional[str]]:
    """Repoint a lookup column's ``SchemaXml`` at the target list.

    A lookup column is recreated from its source ``SchemaXml``, which names the
    *source* list (``List="{source-guid}"``). Replayed verbatim onto another site
    the target column points at a list id that does not exist there, so the column
    is broken and every value written to it is silently dropped. Given a
    ``list_id_map`` (normalized source list id -> normalized target list id) this
    rewrites the attribute to the target list.

    Returns ``(schema, unresolved)``: the rewritten schema (or ``None`` when the
    field must be skipped), and the unresolved source list id when the referenced
    list is not part of the migration (so the caller can warn).
    """
    schema = FieldSchema.parse(schema_xml)
    if schema is None or schema.type_name not in LOOKUP_FIELD_TYPES:
        return schema_xml, None
    if schema.list_id is None:
        return schema_xml, None
    referenced = normalize_guid(schema.list_id)
    if referenced is None:
        # ``List="UserInfo"`` (the User column's user-information list) is a
        # keyword, portable as-is.
        return schema_xml, None
    target = (list_id_map or {}).get(referenced)
    if target is None:
        return None, referenced
    return schema.with_list(target).to_xml(), None


def _ensure_taxonomy_field(container: SPList | Web, definition: FieldDefinition, warnings: List[str]) -> Optional[Field]:
    """Recreate a managed-metadata column bound to the same term set on the target.

    A taxonomy column cannot be replayed from its ``SchemaXml``: that schema names
    the *source* web's hidden TaxonomyHiddenList and note field, so the copy ends
    up pointing at columns that do not exist on the target and every value is
    dropped. ``TaxonomyField.create`` lets SharePoint provision a fresh hidden
    note column and bind ``LookupList`` to the target web's TaxonomyHiddenList.

    Returns the pending column (its create is only submitted on the context's next
    ``execute_query()``), or ``None`` when it could not even be queued.
    """
    name = definition.internal_name
    term_set = schema_property(definition.schema_xml, "TermSetId")
    if not term_set:
        warning = f"taxonomy column '{name}' was not recreated: its term set id could not be read"
        logger.debug(warning)
        warnings.append(warning)
        return None
    from office365.sharepoint.taxonomy.field import TaxonomyField

    try:
        return TaxonomyField.create(
            container.fields,
            name,
            term_set,
            schema_property(definition.schema_xml, "SspId"),
            is_multi_valued_column(definition.type_as_string, definition.allow_multiple_values),
        )
    except Exception as exc:  # noqa: BLE001 - best effort, surfaced as a warning
        warning = f"taxonomy column '{name}' could not be recreated: {exc}"
        logger.debug(warning)
        warnings.append(warning)
        return None


@site_access(SiteLevel.MANAGE)
def provision_list_structure(
    sp_list: SPList,
    structure: ListStructure,
    *,
    on_conflict: str = "skip",
    content_type_map: Dict[str, str] | None = None,
    list_id_map: Dict[str, str] | None = None,
) -> List[str]:
    """Recreate a captured list structure on ``sp_list`` (idempotent).

    Ensures the captured user columns exist, the custom content types exist with their
    field links, the views exist, and the container settings are applied. Existing
    structure is left intact with ``on_conflict="skip"`` (default); ``"update"``
    reconciles content type metadata and view settings where supported.

    The steps below run in the order the service makes possible, not in the order the
    snapshot lists its parts: a field link cannot be added to a content type the server
    does not have yet, and a view is only recreated with the columns the target list
    actually carries. Each step reports what it could not apply as a warning instead of
    failing the list.

    Unlike the deferred ``ensure_*`` primitives this executes the requests, so it can be
    called right after creating/resolving the target list and before content is copied.
    Run it again and it is a no-op.

    Args:
        sp_list: The target SharePoint list (its container must already exist).
        structure: A snapshot from :func:`capture_list_structure`.
        on_conflict: ``"skip"`` (default) or ``"update"``.
        content_type_map: An optional mapping to populate with source→target content
            type identifiers (only where they differ). SharePoint assigns recreated
            list content types a fresh ``StringId``, so this lets a caller rewrite an
            item's ``ContentTypeId`` to the target one (see
            :class:`~office365.migration.map.ContentTypeMap`).
        list_id_map: An optional mapping of **normalized** source list ids to target
            list ids, used to repoint a lookup column's ``SchemaXml`` at the target
            list (see :func:`rewrite_lookup_schema`). When a lookup references a list
            absent from the map, the column is skipped and reported as a warning
            rather than created broken.

    Returns:
        Human-readable warnings for anything the server would not let us apply
        (unlinked content type columns, or lookup columns into a list that is not
        part of the migration); empty when fully applied.
    """
    if on_conflict not in ("skip", "update"):
        raise ValueError(f"on_conflict must be 'skip' or 'update', got {on_conflict!r}")

    warnings: List[str] = []

    # Settings first, because the item copy depends on them: an item's approval status is
    # only stored on a list that has content approval enabled. The validation pair comes
    # last instead, once the columns its formula may name exist.
    _apply_list_settings(sp_list, structure, warnings, validation=False)

    if structure.content_types_enabled:
        sp_list.ensure_content_types_enabled()

    _provision_columns(sp_list, structure, list_id_map, warnings)
    created = _provision_content_types(sp_list, structure, on_conflict)
    warnings.extend(_link_content_types(sp_list, structure, created, content_type_map))
    _provision_views(sp_list, structure, warnings, on_conflict)

    _apply_list_settings(sp_list, structure, warnings, validation=True)

    sp_list.execute_query()
    _apply_formatting(sp_list, structure, warnings)
    return warnings


def _provision_columns(
    sp_list: SPList, structure: ListStructure, list_id_map: Dict[str, str] | None, warnings: List[str]
) -> None:
    """Queue a create for each captured column, managed metadata last."""
    taxonomy: List[FieldDefinition] = []
    for definition in structure.fields:
        if not definition.schema_xml:
            continue
        if definition.is_taxonomy:
            taxonomy.append(definition)
        else:
            _queue_column(sp_list, definition, list_id_map, warnings)
    if taxonomy:
        _provision_taxonomy_columns(sp_list, taxonomy, warnings)


def _queue_column(
    sp_list: SPList, definition: FieldDefinition, list_id_map: Dict[str, str] | None, warnings: List[str]
) -> None:
    """Queue a create for one captured column, or say why the target cannot carry it.

    An external-data column is a *reference* into a BDC model: replaying its schema would
    create a column that resolves nothing on the target, so it is reported here and the
    list itself is reported as a handoff.
    """
    if definition.is_external_data:
        _report_skipped_column(
            warnings,
            definition.internal_name,
            "it is bound to an external (BCS) content type, which a client-side migration cannot provision",
        )
        return
    schema_xml, unresolved = rewrite_lookup_schema(definition.schema_xml, list_id_map)
    if unresolved is not None:
        _report_skipped_column(
            warnings,
            definition.internal_name,
            f"it is a lookup into list {{{unresolved}}}, which is not part of this migration",
        )
        return
    assert schema_xml is not None  # a skipped lookup always names its unresolved list id
    sp_list.fields.ensure_xml(schema_xml, definition.internal_name)


def _provision_taxonomy_columns(sp_list: SPList, definitions: List[FieldDefinition], warnings: List[str]) -> None:
    """Recreate managed-metadata columns, skipping the ones the list already carries.

    They are not created from their schema like the rest (``TaxonomyField.create`` binds
    the target web's own hidden taxonomy list), and they follow the scalar columns
    because the read below is what executes those creates. The read is also what tells an
    existing column from a missing one: recreating one adds a duplicate hidden note field
    beside a second column of the same name.
    """
    existing = {field.internal_name for field in sp_list.fields.get().execute_query() if field.internal_name}
    for definition in definitions:
        if definition.internal_name in existing:
            continue
        _ensure_taxonomy_field(sp_list, definition, warnings)
    sp_list.execute_query()


def _report_skipped_column(warnings: List[str], internal_name: str, reason: str) -> None:
    """Name the column and the reason in one line, for the log and for the caller."""
    warning = f"column '{internal_name}' was not recreated: {reason}"
    logger.debug(warning)
    warnings.append(warning)


def _provision_content_types(
    sp_list: SPList, structure: ListStructure, on_conflict: str
) -> "List[Tuple[str, ContentTypeDefinition]]":
    """Queue a create for each captured custom content type, paired with its target name.

    Only a custom content type is replayed: a built-in one belongs to the target web, and
    copying its identifier would claim to be it. The name comes back with the definition
    because that is the key its field links are looked up by once the server has it.
    """
    created = [(item.name, item) for item in structure.content_types if item.name and item.is_custom]
    for name, definition in created:
        sp_list.content_types.ensure(
            name,
            definition.description,
            definition.group,
            content_type_id=definition.string_id,
            on_conflict=on_conflict,
        )
    return created


def _link_content_types(
    sp_list: SPList,
    structure: ListStructure,
    created: "List[Tuple[str, ContentTypeDefinition]]",
    content_type_map: Dict[str, str] | None,
) -> List[str]:
    """Link the captured columns to the content types the target list now has.

    The read executes everything queued before it -- the field and content type creates --
    and a link can only be attempted against a content type the server knows, so the read
    is the step and not an optimisation. It is skipped when there is nothing to link and
    no id map to fill.
    """
    if not created and content_type_map is None:
        return []
    loaded = {
        content_type.name: content_type
        for content_type in sp_list.content_types.get().execute_query()
        if content_type.name
    }
    # Only captured user columns can be (re)linked. A content type's field links also name
    # every built-in and SharePoint-owned column (Title, FileLeafRef, framework columns)
    # which this module deliberately does not recreate: attempting to link one is a
    # guaranteed server error, so they are left to the target list's own defaults.
    available = {definition.internal_name for definition in structure.fields if definition.internal_name}
    warnings = _reconcile_field_links(
        [
            (loaded[name], definition.field_internal_names)
            for name, definition in created
            if name in loaded and definition.field_internal_names
        ],
        available,
    )
    if content_type_map is not None:
        content_type_map.update(ContentTypeMap.build(structure.content_types, loaded.values()).entries)
    return warnings


def _provision_views(sp_list: SPList, structure: ListStructure, warnings: List[str], on_conflict: str) -> None:
    """Recreate the captured views with the columns the target list actually has."""
    if not structure.views:
        return
    columns = _existing_field_names(sp_list)
    for view in structure.views:
        sp_list.views.ensure_view(
            view.title,
            fields=_view_fields(view, columns, warnings),
            row_limit=view.row_limit,
            view_type=view.view_type,
            paged=view.paged,
            personal_view=view.personal_view,
            on_conflict=on_conflict,
        )


def _existing_field_names(sp_list: SPList) -> Set[str]:
    """The internal names of the columns ``sp_list`` actually carries.

    One read, and only when the snapshot has views to replay. It is what lets a view
    be recreated on a list whose type cannot hold every captured column (a plain
    list's ``LinkTitle`` on a document library) instead of failing the whole replay
    on ``Column 'LinkTitle' does not exist`` — measured live, 2026-02.
    """
    return {
        field.internal_name
        for field in sp_list.fields.select(["InternalName"]).get().execute_query()
        if field.internal_name
    }


def _view_fields(view: ViewDefinition, view_columns: Set[str], warnings: List[str]) -> List[str] | None:
    """The captured view's columns, minus the ones the target has no column for.

    ``None`` means "the view's own defaults": either the snapshot named no columns or
    none of them exist on the target. A dropped column is reported, never silent —
    the view is still created, which is why the replay stays best-effort.
    """
    wanted = [name for name in view.field_internal_names if name]
    missing = [name for name in wanted if name not in view_columns]
    if not missing:
        return wanted or None
    warnings.append(f"view '{view.title}' was created without {', '.join(missing)}: the target list has no such column")
    return [name for name in wanted if name in view_columns] or None


def _apply_formatting(sp_list: SPList, structure: ListStructure, warnings: List[str]) -> None:
    """Replay the column and view formatting JSON the target does not carry.

    Column formatting lives on the column and row formatting on the view, and both
    are a plain ``MERGE`` on the entity — so both run once the columns and views
    exist. A column the server keeps sealed swallows the write without an error, so
    the pass reads both sides back and reports what did not take rather than
    claiming success.

    An SPFx field customizer is a pointer into a deployed solution: it cannot work
    on a target that does not have that solution, so it is reported, never copied.
    """
    for definition in structure.fields:
        if definition.client_side_component_id:
            warnings.append(
                f"column '{definition.internal_name}' carries an SPFx field customizer "
                f"({definition.client_side_component_id}), which is not carried: the solution has to be "
                "deployed on the target"
            )
    column_formatters = {
        definition.internal_name: definition.custom_formatter
        for definition in structure.fields
        if definition.custom_formatter and definition.internal_name
    }
    view_formatters = {
        view.title: view.custom_formatter for view in structure.views if view.custom_formatter and view.title
    }
    if not column_formatters and not view_formatters:
        return

    written = False
    for name, formatter in column_formatters.items():
        field = sp_list.fields.get_by_internal_name_or_title(name).get().execute_query()
        if field.custom_formatter == formatter:
            continue
        field.set_property("CustomFormatter", formatter)
        field.update()
        written = True
    for title, formatter in view_formatters.items():
        view = sp_list.views.get_by_title(title).get().execute_query()
        if view.custom_formatter == formatter:
            continue
        view.set_property("CustomFormatter", formatter)
        view.update()
        written = True
    if not written:
        return
    sp_list.execute_query()

    # A sealed column accepts the MERGE and drops the value: read back, then report.
    current_fields = {
        field.internal_name: field.custom_formatter
        for field in sp_list.fields.select(["InternalName", "CustomFormatter"]).get().execute_query()
        if field.internal_name
    }
    for name, formatter in column_formatters.items():
        if name in current_fields and current_fields[name] != formatter:
            warnings.append(f"column '{name}' kept its own formatting: the target would not accept the formatter")
    current_views = {view.title: view.custom_formatter for view in sp_list.views.get().execute_query()}
    for title, formatter in view_formatters.items():
        if title in current_views and current_views[title] != formatter:
            warnings.append(f"view '{title}' kept its own formatting: the target would not accept the formatter")


def _apply_list_settings(sp_list: SPList, structure: ListStructure, warnings: List[str], *, validation: bool) -> None:
    """Apply the captured container settings the target does not already carry.

    Which settings are missing, which a list of this type cannot carry and which have to land in
    one update are :meth:`~office365.sharepoint.lists.list.List.ensure_settings`'s to answer; what
    a refusal means for the migration is this function's, so the server's sentence becomes a
    fidelity note instead of an error.
    """
    wanted = {name: value for name, value in structure.settings.items() if (name in VALIDATION_SETTINGS) is validation}
    for name, reason in sp_list.ensure_settings(wanted).items():
        warning = f"list setting '{name}' was not applied: {reason}"
        logger.debug(warning)
        warnings.append(warning)


def _content_type_label(content_type: ContentType) -> str:
    """How a content type is named in warnings."""
    return content_type.name or content_type.string_id or "<content type>"


def _read_field_links(context: ClientContext, content_types: "List[ContentType]") -> "Dict[int, Optional[List[str]]]":
    """Read the links of several content types in one round-trip.

    Returns ``{id(content type): [linked column, ...]}``, or ``None`` for a content
    type whose links could not be read. A content type builds a fresh collection per
    access, so the read has to keep the handle it queued against.
    """
    links = {id(content_type): content_type.field_links for content_type in content_types}
    with context.collect_batch_failures() as failures:
        for collection in links.values():
            collection.get()
        context.execute_batch()
    unreadable = {id(query.return_type) for query, _ in failures if query.return_type is not None}
    return {key: None if key in unreadable else collection.names for key, collection in links.items()}


def _reconcile_field_links(targets: "List[Tuple[ContentType, List[str]]]", available: set[str]) -> List[str]:
    """Link the captured columns to each content type in as few round-trips as possible.

    Only columns in ``available`` (the captured user columns) or already linked
    are attempted; every other captured link names a built-in/SharePoint-owned
    column the target list provides itself, so it is skipped rather than sent to
    the server as a guaranteed failure.

    The content types are reconciled together: their links are read in one
    ``$batch`` and the missing ones are added in a second, so a content type with
    seven links costs a share of two requests instead of seven round-trips.

    The links are then read back, and that re-read is what the warnings report.
    It is not redundant: the adds travel in a change set, which the server applies
    atomically, so one refused column rolls back its siblings while their
    sub-responses still say ``200``. The order is restored per content type only
    when the server did not keep the captured one — a ``Reorder`` rejection is
    therefore attributable to the content type that caused it.

    Returns a list of warnings for content types whose links could not be read and
    for columns that are not linked afterwards. Adding a link for a ready column
    is a no-op; adding one for a column SharePoint does not consider part of the
    content type fails (``Column '<name>' does not exist``), which is a REST
    limitation rather than a client error, so it is reported instead of raised.
    """
    warnings: List[str] = []
    if not targets:
        return warnings
    context = targets[0][0].context
    content_types = [content_type for content_type, _ in targets]

    before = _read_field_links(context, content_types)
    plan: "List[Tuple[ContentType, str, List[str], List[str]]]" = []  # linked, to link
    for content_type, internal_names in targets:
        label = _content_type_label(content_type)
        existing = before.get(id(content_type))
        if existing is None:
            warnings.append(f"content type '{label}': field links could not be read")
            continue
        skipped = [name for name in internal_names if name not in existing and name not in available]
        if skipped:
            logger.debug(
                "content type %r: left %d built-in column(s) to the target list: %s",
                label,
                len(skipped),
                ", ".join(sorted(skipped)),
            )
        linkable = [name for name in internal_names if name in existing or name in available]
        plan.append((content_type, label, existing, linkable))

    if not plan:
        return warnings

    # One round-trip for every missing link. A rejected sub-request is recorded
    # rather than raised (see ``collect_batch_failures``), and the re-read below
    # decides the outcome; the recorded failures are kept for the log.
    queued: Dict[int, "Tuple[str, str]"] = {}
    with context.collect_batch_failures() as add_failures:
        for content_type, label, existing, linkable in plan:
            for internal_name in linkable:
                if internal_name not in existing:
                    queued[id(content_type.field_links.add(internal_name))] = (label, internal_name)
        context.execute_batch()
    # The server's reason is the useful half of the warning; keep it against the
    # column it belongs to, and let the re-read decide whether it still applies.
    refused = {queued[id(query.return_type)]: exc for query, exc in add_failures if id(query.return_type) in queued}

    # Nothing was queued ⇒ nothing can have changed; skip the read-back.
    after = _read_field_links(context, [content_type for content_type, *_ in plan]) if queued else before
    for content_type, label, _existing, linkable in plan:
        linked = after.get(id(content_type))
        if linked is None:
            warnings.append(f"content type '{label}': field links could not be read back")
            continue
        missing = [name for name in linkable if name not in linked]
        for internal_name in missing:
            reason = refused.get((label, internal_name))
            suffix = f": {refusal(reason)}" if reason is not None else ""
            warning = f"content type '{label}': column '{internal_name}' was not linked{suffix}"
            logger.debug(warning)
            warnings.append(warning)
        if missing or [name for name in linked if name in linkable] == linkable:
            continue  # cannot order a column the server refused, or already in order
        try:
            content_type.field_links.reorder(linkable).execute_query()
        except ClientRequestException as exc:
            warning = f"content type '{label}': field link order was not applied: {refusal(exc)}"
            logger.debug(warning)
            warnings.append(warning)
    return warnings


# --- web scope ---------------------------------------------------------------
#
# A site column and a site content type live at *web* scope. REST can create both
# (`web.fields` / `web.content_types`), but it cannot *link* a fresh site column to
# a content type (`FieldLinks` answers `Column '<name>' does not exist`), and the
# server assigns content types their own identifiers. Provisioning therefore
# replays a source list's structure onto the target *list*, which is faithful for
# the list and lossy for the web. These helpers name the loss.

#: Web field properties needed to tell a user-facing column from a system one: the verdict is
#: :attr:`~office365.sharepoint.fields.field.Field.is_user_defined`, and its flags are the
#: ``provenance`` facet.
_WEB_FIELD_SELECT = list(TypeSchema.of(Field).columns_of_facet(PROVENANCE))

#: Web content type properties needed to compare presence (ids are not preserved).
_WEB_CONTENT_TYPE_SELECT = ["Name", "Hidden"]

#: Names listed inline in a note before it is truncated.
_MAX_WEB_SCOPE_NAMES = 5


@dataclass
class WebScopeStructure:
    """Web-scope definitions the target web lacks after a per-list replay.

    Attributes:
        columns: Internal names of source web columns with no counterpart on the target web.
        content_types: Names of source web content types absent from the target web.
    """

    columns: List[str] = dc_field(default_factory=list)
    content_types: List[str] = dc_field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        """Whether the target web already carries every web-scope definition."""
        return not self.columns and not self.content_types

    def to_dict(self) -> JsonObject:
        """A JSON-serializable form."""
        return {"columns": list(self.columns), "content_types": list(self.content_types)}


def _web_scope_columns(web: Web) -> List[str]:
    """The user-facing column names registered on ``web`` (one projected GET)."""
    loaded = web.fields.select(_WEB_FIELD_SELECT).get().execute_query()
    return sorted(column.internal_name for column in loaded if column.is_user_defined and column.internal_name)


def _web_scope_content_types(web: Web) -> List[str]:
    """The content type names registered on ``web`` (one projected GET)."""
    loaded = web.content_types.select(_WEB_CONTENT_TYPE_SELECT).get().execute_query()
    return sorted(
        {content_type.name for content_type in loaded if content_type.name and content_type.hidden is not True}
    )


def compare_web_scope_structure(source_web: Web, target_web: Web) -> WebScopeStructure:
    """Web-scope columns/content types of ``source_web`` that ``target_web`` lacks.

    Two projected GETs per web, read-only. The comparison is *by presence*:
    columns by internal name, content types by name-casefolded (a content type's
    ``string_id`` is assigned by the server and is not preserved by a copy, so it
    cannot be the key).

    Args:
        source_web: The web the migration reads structure from.
        target_web: The web the migration replays it onto.
    """
    source_columns = _web_scope_columns(source_web)
    target_columns = set(_web_scope_columns(target_web))
    source_content_types = _web_scope_content_types(source_web)
    target_content_types = {name.casefold() for name in _web_scope_content_types(target_web)}
    return WebScopeStructure(
        columns=[name for name in source_columns if name not in target_columns],
        content_types=[name for name in source_content_types if name.casefold() not in target_content_types],
    )


def _sample_names(names: List[str]) -> str:
    """Name a few entries inline, counting the rest."""
    shown = ", ".join(names[:_MAX_WEB_SCOPE_NAMES])
    if len(names) <= _MAX_WEB_SCOPE_NAMES:
        return shown
    return f"{shown} (+{len(names) - _MAX_WEB_SCOPE_NAMES} more)"


def web_scope_note(missing: WebScopeStructure, source_url: Optional[str] = None) -> Optional[str]:
    """A warning line for the web-scope gap, or ``None`` when there is none.

    Args:
        missing: The result of :func:`compare_web_scope_structure`.
        source_url: The *source* web's URL. The note names the affected target by
            its source, because the target web handle is often not URL-loaded and
            one note is emitted per web pair anyway.
    """
    if missing.is_empty:
        return None
    parts: List[str] = []
    if missing.columns:
        parts.append(f"{len(missing.columns)} column(s): {_sample_names(missing.columns)}")
    if missing.content_types:
        parts.append(f"{len(missing.content_types)} content type(s): {_sample_names(missing.content_types)}")
    return (
        f"web-scope structure is incomplete: the target of {source_url or 'this web'} lacks "
        + "; ".join(parts)
        + " — structure replay is per list, so a list that uses one still gets a list-scoped copy, "
        "but the web-level definition (and its inheritance by the web's other lists) is missing; "
        "web-scope columns are replayed when structure provisioning is on, and a web-scope content "
        "type cannot be attached over REST, so create that out of band (CSOM/PnP)"
    )


@dataclass
class WebScopeProvisionReport:
    """What web-scope column provisioning did, and what the server would not do.

    Attributes:
        created: Internal names of the columns now registered on the target web.
        present: Internal names the target web already carried.
        skipped: Notes for the source columns deliberately not created — a column
            bound to a BCS model, a lookup into a list the migration does not carry,
            or a column whose schema could not be read.
        failed: Internal name -> why the server would not create it.
    """

    created: List[str] = dc_field(default_factory=list)
    present: List[str] = dc_field(default_factory=list)
    skipped: List[str] = dc_field(default_factory=list)
    failed: Dict[str, str] = dc_field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        """Whether every source column was already present (nothing to do, nothing to say)."""
        return not self.created and not self.skipped and not self.failed

    def warnings(self) -> List[str]:
        """The skipped and failed columns as warning lines."""
        notes = list(self.skipped)
        notes.extend(f"web column '{name}' was not created: {reason}" for name, reason in sorted(self.failed.items()))
        return notes

    def summary(self) -> str:
        """One line naming what was created, or ``""`` when nothing was."""
        if not self.created and not self.failed:
            return ""
        parts = [f"{len(self.created)} created"]
        if self.present:
            parts.append(f"{len(self.present)} already present")
        if self.skipped:
            parts.append(f"{len(self.skipped)} skipped")
        if self.failed:
            parts.append(f"{len(self.failed)} failed")
        return "web-scope columns: " + ", ".join(parts)

    def to_dict(self) -> JsonObject:
        """A JSON-serializable form."""
        return {
            "created": list(self.created),
            "present": list(self.present),
            "skipped": list(self.skipped),
            "failed": dict(self.failed),
        }


def _web_field_definition(web: Web, name: str) -> Optional[FieldDefinition]:
    """One web column's full definition (``SchemaXml`` included), or ``None``."""
    try:
        field = web.fields.get_by_internal_name_or_title(name).get().execute_query()
    except Exception as e:  # noqa: BLE001 — an unreadable column is reported by the caller
        logger.debug("read web column '%s' failed: %s", name, e)
        return None
    return FieldDefinition.from_field(field)


def _web_column_exists(web: Web, name: str) -> bool:
    """Whether ``name`` is a field of ``web`` now (the verification after a create)."""
    try:
        web.fields.get_by_internal_name_or_title(name).get().execute_query()
    except Exception:  # noqa: BLE001 — absent or unreadable means "not there"
        return False
    return True


def _create_web_column(web: Web, schema_xml: str, name: str, report: WebScopeProvisionReport) -> None:
    """Create one column from its schema and verify it by presence.

    SharePoint Online registers the column and *then* raises
    ``SPFieldValidationException`` ("The object has been updated by another user
    since it was last fetched"), so the exception is not evidence of failure: what
    the web carries afterwards is. The one exception is a name that is already
    taken: the server refuses the create with "A duplicate field name ... was
    found", and the web's own collection read does not have to list it (a subsite
    can answer that read with nothing at all), so the refusal is the only evidence
    that the name is reachable — and it is not a failure to copy onto it.
    """
    error: Optional[BaseException] = None
    try:
        web.fields.create_field_as_xml(schema_xml).execute_query()
    except Exception as e:  # noqa: BLE001 — verified by presence below instead
        error = e
        logger.debug("create web column '%s' raised: %s", name, e)
    if _web_column_exists(web, name):
        report.created.append(name)
        return
    if error is not None and "duplicate field name" in str(error).lower():
        report.present.append(name)
        return
    report.failed[name] = str(error or "the column is not on the web after the create")


def _provision_web_column(
    source_web: Web,
    target_web: Web,
    name: str,
    list_id_map: Dict[str, str] | None,
    report: WebScopeProvisionReport,
) -> None:
    """Create one missing web column, recording in ``report`` why it is not there."""
    definition = _web_field_definition(source_web, name)
    if definition is None or not definition.schema_xml:
        report.skipped.append(f"web column '{name}' was not recreated: its schema could not be read")
        return
    schema_xml: str = definition.schema_xml
    if definition.is_external_data:
        report.skipped.append(
            f"web column '{name}' was not recreated: it is bound to an external (BCS) content type, "
            "which a client-side migration cannot provision"
        )
        return
    if definition.is_taxonomy:
        notes: List[str] = []
        created = _ensure_taxonomy_field(target_web, definition, notes)
        if created is not None:
            try:
                created.execute_query()
            except Exception as e:  # noqa: BLE001 — verified by presence below instead
                logger.debug("create web taxonomy column '%s' raised: %s", name, e)
        if _web_column_exists(target_web, name):
            report.created.append(name)
        else:
            report.failed[name] = notes[-1] if notes else "the taxonomy column is not on the web after the create"
        return
    rewritten, unresolved = rewrite_lookup_schema(schema_xml, list_id_map)
    if unresolved is not None:
        report.skipped.append(
            f"web column '{name}' was not recreated: it is a lookup into list {{{unresolved}}}, "
            "which is not part of this migration"
        )
        return
    _create_web_column(target_web, rewritten or schema_xml, name, report)


def provision_web_scope_columns(
    source_web: Web,
    target_web: Web,
    *,
    list_id_map: Dict[str, str] | None = None,
) -> WebScopeProvisionReport:
    """Register the source web's site columns on ``target_web`` (idempotent).

    Structure replay is per list, so a column a web defines at *site* scope was
    recreated as a list column on every target list that happened to have it and
    nowhere else: the web-level definition, and its inheritance by any other list,
    stayed missing. This closes that gap for the columns REST can create.

    Run it **before** the per-list replay: a list's ``Fields`` collection includes
    the site columns it inherits, so a replayed list then uses the web column
    instead of minting a second, list-scoped copy of it.

    A column is recreated from its source ``SchemaXml`` (origin attributes stripped
    by :meth:`~office365.sharepoint.fields.field.Field.schema_xml_for_copy`), a
    lookup is repointed at the target list, and a managed-metadata column goes
    through ``TaxonomyField.create`` so it binds the target web's own hidden
    taxonomy list instead of the source's. Content types are deliberately not
    attempted: SharePoint Online refuses a field link on a site-scope content type
    over REST, so a recreated one would be empty.

    Args:
        source_web: The web the migration reads structure from.
        target_web: The web the columns are registered on.
        list_id_map: Normalized source list id -> target list id, for a lookup
            column (see :func:`rewrite_lookup_schema`).
    """
    report = WebScopeProvisionReport()
    target_names = set(_web_scope_columns(target_web))
    for name in _web_scope_columns(source_web):
        if name in target_names:
            report.present.append(name)
            continue
        _provision_web_column(source_web, target_web, name, list_id_map, report)
    return report
