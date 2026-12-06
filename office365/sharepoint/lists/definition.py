"""A list's definition: the container, columns, content types and views a replay reproduces.

A whole-site migration recreates each target list container, but content copied into a list
whose custom columns, content types or views do not exist yet has nowhere to land.
:meth:`~office365.sharepoint.lists.list.List.definition` reads one off a live list (GETs only)
and this module holds what it returns, which round-trips through :meth:`ListDefinition.to_json`
and :meth:`ListDefinition.from_json` so a plan can be captured once and replayed later.

What a definition holds, and why each part is here:

* **Columns** — the ones the site owns
  (:attr:`~office365.sharepoint.fields.field.Field.is_user_defined`), with their ``SchemaXml``
  prepared for ``CreateFieldAsXml``. A built-in or feature-injected column is one a target list
  already has.
* **Content types** — the visible ones, each with its ordered field links, which the service
  keeps as a resource beside the model rather than as a member of it.
* **Views** — the visible, non-personal ones, with their columns in display order.
* **Settings** — the container's own policy (versioning and its limits, content approval and
  draft visibility, attachments, item-level read/write permissions, list validation).

A definition is a *projection of the model*, not a re-spelling of it: a captured column **is** a
:class:`~office365.sharepoint.fields.field.Field` and a captured content type is the
:class:`~office365.sharepoint.contenttypes.content_type.ContentType` plus the one fact the model
does not carry (the order of its links).
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional, Tuple

from office365.runtime.schema import TypeSchema
from office365.runtime.types.odata_property import DEFINITION, PROVENANCE
from office365.sharepoint.contenttypes.content_type import ContentType
from office365.sharepoint.fields.field import Field
from office365.sharepoint.fields.schema import FieldSchema
from office365.sharepoint.lists.base_type import is_document_library
from office365.sharepoint.views.view import View

if TYPE_CHECKING:
    from office365.sharepoint.client_context import ClientContext
    from office365.sharepoint.contenttypes.fieldlinks.field_link import FieldLink

__all__ = [
    "CAPTURE_COLUMNS",
    "SNAPSHOT_VERSION",
    "ColumnDelta",
    "ContentTypeDefinition",
    "DefinitionDiff",
    "ListDefinition",
    "SettingDelta",
    "ViewDefinition",
]

#: The shape of a definition's JSON form. The mapping is anonymous on purpose -- a reader is
#: the one place that knows which name is which member, and the dataclass is the shape -- so
#: this names "a JSON object", not "a bag of anything".
JsonObject = dict[str, Any]

#: What a definition file's ``version`` says. Version 1 spelled every column, content type and
#: view as a hand-written dataclass member; from version 2 on, each definition is the *model's*
#: own document, so a version-1 file cannot be read and :meth:`ListDefinition.from_json` says so.
SNAPSHOT_VERSION = 2

#: Field properties requested per column, and nothing else: the two roles a column's members
#: play — what it *is* (the ``definition`` facet) and where it came from (the ``provenance``
#: facet, which is also what :attr:`~office365.sharepoint.fields.field.Field.is_user_defined`
#: decides on). Both roles are declared on the members themselves, so a raw name here cannot go
#: stale. ``AllowMultipleValues`` is the one name ``SP.Field`` does not declare (it is on
#: ``SP.FieldLookup``) and the one classification the schema cannot answer — see
#: :attr:`~office365.sharepoint.fields.field.Field.is_multi_valued`.
CAPTURE_COLUMNS = [
    *TypeSchema.of(Field).columns_of_facet(DEFINITION),
    *TypeSchema.of(Field).columns_of_facet(PROVENANCE),
    "AllowMultipleValues",
]


def _list_schema() -> TypeSchema:
    """``SP.List``'s declarations, asked at call time: ``list.py`` imports this module."""
    from office365.sharepoint.lists.list import List

    return TypeSchema.of(List)


@dataclass
class ContentTypeDefinition:
    """A content type bound to the list, with the field links a replay can attach.

    The definition *is* the model object — a
    :class:`~office365.sharepoint.contenttypes.content_type.ContentType` states its own name,
    identifier, group, description and flags, and a definition stores them as the service gave
    them. What a content type cannot state is the *ordered* link list: ``field_links`` is a
    resource of its own, read by a request rather than carried as a member. So the pair is the
    whole of a replayable definition, and it is the whole of this class.
    """

    content_type: ContentType
    field_internal_names: List[str] = dc_field(default_factory=list)

    def to_json(self) -> JsonObject:
        """The definition's JSON form: the service's document, plus the links beside it."""
        return {
            "content_type": self.content_type.to_json(),
            "field_internal_names": list(self.field_internal_names),
        }

    @classmethod
    def from_json(cls, data: JsonObject, context: "ClientContext") -> "ContentTypeDefinition":
        """Rebuild a content type's definition from :meth:`to_json` output."""
        return cls(
            content_type=ContentType(context).hydrate(data.get("content_type") or {}),
            field_internal_names=[name for name in data.get("field_internal_names") or [] if name],
        )

    @classmethod
    def from_content_type(
        cls, content_type: ContentType, links: Iterable["FieldLink"], replayable: Optional[set[str]] = None
    ) -> "ContentTypeDefinition":
        """The definition of a live content type, with the links this migration can replay.

        ``replayable`` is the set of internal names the definition can recreate on another list.
        A link naming anything else (a built-in column, a server-provisioned framework column
        such as ``MediaServiceMetadata``) is dropped: the column is not captured either, so
        keeping the link would make every replayed library report a field link it was never
        going to have.
        """
        names = [name for name in (link.field_internal_name for link in links) if name]
        if replayable is not None:
            names = [name for name in names if name in replayable]
        return cls(content_type=content_type, field_internal_names=names)


@dataclass
class ViewDefinition:
    """A list view, with its columns in display order.

    Same split as a content type: a :class:`~office365.sharepoint.views.view.View` states its
    own title, type, limits and flags, and the column list is a ``ViewFields`` resource it does
    not carry as a member.
    """

    view: View
    field_internal_names: List[str] = dc_field(default_factory=list)

    def to_json(self) -> JsonObject:
        """The definition's JSON form: the service's document, plus the columns beside it."""
        return {"view": self.view.to_json(), "field_internal_names": list(self.field_internal_names)}

    @classmethod
    def from_json(cls, data: JsonObject, context: "ClientContext") -> "ViewDefinition":
        """Rebuild a view's definition from :meth:`to_json` output."""
        return cls(
            view=View(context).hydrate(data.get("view") or {}),
            field_internal_names=[name for name in data.get("field_internal_names") or [] if name],
        )

    @classmethod
    def from_view(cls, view: View, field_names: Iterable[str]) -> "ViewDefinition":
        """The definition of a live view, given its column names in display order."""
        return cls(view=view, field_internal_names=[name for name in field_names if name])

    def fields_on(self, available: Iterable[str]) -> Tuple[List[str] | None, List[str]]:
        """This view's columns as a list carrying ``available`` can hold them, and the rest.

        ``None`` for the first answer means "the view's own defaults": either the definition
        named no columns, or none of them exist on that list. The names it cannot hold come back
        rather than being dropped silently, because such a view is still created without them.
        """
        usable: List[str] = []
        missing: List[str] = []
        for name in self.field_internal_names:
            (usable if name in available else missing).append(name)
        return usable or None, missing


# --- what a definition has that another does not ------------------------------------


@dataclass
class ColumnDelta:
    """A column the compared definition carries, but not as this one defines it.

    A column absent from the other side is not a delta of this shape: there is nothing to
    compare it against, so it is reported by name alone
    (:attr:`DefinitionDiff.missing_columns`).
    """

    name: str
    attributes: Dict[str, Tuple[object, object]] = dc_field(default_factory=dict)
    formatting: bool = False


@dataclass(frozen=True)
class SettingDelta:
    """One container setting the compared definition states differently."""

    name: str
    wanted: object
    found: object


@dataclass(frozen=True)
class DefinitionDiff:
    """What a definition has that another does not reproduce.

    Facts, not sentences: a name, an attribute name, a value. How a difference is *reported* --
    which line says what, what a missing column means for the migration -- belongs to the
    caller, so one comparison serves a verifier, an evidence pack and a server-side gate alike.
    """

    missing_columns: Tuple[str, ...] = ()
    column_differences: Tuple[ColumnDelta, ...] = ()
    missing_content_types: Tuple[str, ...] = ()
    missing_field_links: Tuple[Tuple[str, str], ...] = ()
    missing_views: Tuple[str, ...] = ()
    setting_differences: Tuple[SettingDelta, ...] = ()
    view_formatting_differences: Tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        """Whether the compared definition reproduces every element of this one."""
        return not (
            self.missing_columns
            or self.column_differences
            or self.missing_content_types
            or self.missing_field_links
            or self.missing_views
            or self.setting_differences
            or self.view_formatting_differences
        )


def _attribute_differences(wanted: Field, found: Field, ignore: Iterable[str]) -> Dict[str, Tuple[object, object]]:
    """The schema attributes two columns state differently, with both values.

    ``ignore`` is the caller's: which attributes a comparison may disregard (the container and
    server-assigned ones, which always differ across sites) is policy, not a fact about columns.
    A schema that cannot be read on either side answers no difference -- an unreadable column is
    the caller's to report, not an attribute-level mismatch.
    """
    expected = FieldSchema.comparable(wanted.schema_xml, ignore=ignore)
    actual = FieldSchema.comparable(found.schema_xml, ignore=ignore)
    if not expected or not actual:
        return {}
    return {
        name: (expected.get(name), actual.get(name))
        for name in sorted(set(expected) | set(actual))
        if expected.get(name) != actual.get(name)
    }


@dataclass
class ListDefinition:
    """A list's container metadata and the structure a replay reproduces.

    The container facts are this class's own — a ``List`` model is not what a capture returns.
    Its three lists hold the *library's* objects, so a definition is the model, not a re-spelling
    of it: a column states its name, its schema and its flags
    (:class:`~office365.sharepoint.fields.field.Field`), and the two ordered link lists the
    service keeps beside the model are carried beside it too.
    """

    title: Optional[str] = None
    base_template: Optional[int] = None
    base_type: Optional[int] = None
    description: Optional[str] = None
    content_types_enabled: Optional[bool] = None
    settings: Dict[str, object] = dc_field(default_factory=dict)
    fields: List[Field] = dc_field(default_factory=list)
    content_types: List[ContentTypeDefinition] = dc_field(default_factory=list)
    views: List[ViewDefinition] = dc_field(default_factory=list)

    @property
    def is_document_library(self) -> bool:
        """Whether the defined list is a document library, read off its ``BaseType``."""
        return is_document_library(self.base_type)

    def diff(self, target: "ListDefinition", *, ignore: Iterable[str] = ()) -> DefinitionDiff:
        """What this definition has that ``target`` does not reproduce.

        The direction is source to target, and only that way: a target list carries built-in
        columns, content types and views of its own, so an element found only there is not a
        difference. An element present on both sides can still differ -- a required flag
        dropped, a choice list truncated, a validation formula lost -- which is what
        :class:`ColumnDelta` and :class:`SettingDelta` state.

        Args:
            target: The definition to compare against, ordinarily the same list on another site.
            ignore: Schema attributes the column comparison disregards, handed to
                :meth:`FieldSchema.comparable <office365.sharepoint.fields.schema.FieldSchema.comparable>`.
                Which attributes always differ across sites is the caller's policy.
        """
        target_fields = {field.internal_name: field for field in target.fields if field.internal_name}
        missing_columns: List[str] = []
        column_differences: List[ColumnDelta] = []
        for field in self.fields:
            name = field.internal_name
            if not name:
                continue
            counterpart = target_fields.get(name)
            if counterpart is None:
                missing_columns.append(name)
                continue
            attributes = _attribute_differences(field, counterpart, ignore)
            formatting = field.custom_formatter != counterpart.custom_formatter
            if attributes or formatting:
                column_differences.append(ColumnDelta(name=name, attributes=attributes, formatting=formatting))

        target_content_types = {item.content_type.name: item for item in target.content_types if item.content_type.name}
        missing_content_types: List[str] = []
        missing_field_links: List[Tuple[str, str]] = []
        for item in self.content_types:
            name = item.content_type.name
            if not name:
                continue
            counterpart = target_content_types.get(name)
            if counterpart is None:
                missing_content_types.append(name)
                continue
            linked = set(counterpart.field_internal_names)
            missing_field_links.extend((name, link) for link in item.field_internal_names if link not in linked)

        target_views = {item.view.title: item for item in target.views if item.view.title}
        missing_views: List[str] = []
        view_formatting: List[str] = []
        for item in self.views:
            title = item.view.title
            if not title:
                continue
            counterpart = target_views.get(title)
            if counterpart is None:
                missing_views.append(title)
            elif item.view.custom_formatter != counterpart.view.custom_formatter:
                view_formatting.append(title)

        schema = _list_schema()
        setting_differences = [
            SettingDelta(name=name, wanted=value, found=target.settings.get(name))
            for name, value in self.settings.items()
            if schema.comparable(name, value) != schema.comparable(name, target.settings.get(name))
        ]

        return DefinitionDiff(
            missing_columns=tuple(sorted(missing_columns)),
            column_differences=tuple(column_differences),
            missing_content_types=tuple(sorted(missing_content_types)),
            missing_field_links=tuple(sorted(missing_field_links)),
            missing_views=tuple(sorted(missing_views)),
            setting_differences=tuple(setting_differences),
            view_formatting_differences=tuple(view_formatting),
        )

    def to_json(self) -> JsonObject:
        """The definition's JSON form: this class's own members, and each model's document."""
        return {
            "version": SNAPSHOT_VERSION,
            "title": self.title,
            "base_template": self.base_template,
            "base_type": self.base_type,
            "description": self.description,
            "content_types_enabled": self.content_types_enabled,
            "settings": dict(self.settings),
            "fields": [field.to_json() for field in self.fields],
            "content_types": [item.to_json() for item in self.content_types],
            "views": [item.to_json() for item in self.views],
        }

    @classmethod
    def from_json(cls, data: JsonObject, context: "ClientContext") -> "ListDefinition":
        """Rebuild a definition from :meth:`to_json` output (unknown keys ignored).

        Args:
            data: The JSON object a definition was written as.
            context: The context the model objects belong to. A model object cannot exist
                without one, and a definition read back from a file belongs to no live site,
                so the reader supplies the one it owns (nothing is sent through it here).

        Raises:
            ValueError: The file states a ``version`` this reader does not know. A version-1
                definition spelled its columns, content types and views by hand, so its members
                are not the service's documents and cannot be hydrated as one.
        """
        version = data.get("version")
        if version != SNAPSHOT_VERSION:
            raise ValueError(
                f"structure snapshot version {version!r} is not {SNAPSHOT_VERSION}: version 1 stores "
                "definitions as hand-written dataclasses rather than the service's own documents, "
                "so it cannot be read as one -- re-capture the structure from the source list"
            )
        return cls(
            title=data.get("title"),
            base_template=data.get("base_template"),
            base_type=data.get("base_type"),
            description=data.get("description"),
            content_types_enabled=data.get("content_types_enabled"),
            settings=dict(data.get("settings") or {}),
            fields=[Field(context).hydrate(item) for item in data.get("fields") or []],
            content_types=[ContentTypeDefinition.from_json(item, context) for item in data.get("content_types") or []],
            views=[ViewDefinition.from_json(item, context) for item in data.get("views") or []],
        )
