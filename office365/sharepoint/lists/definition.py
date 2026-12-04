"""A list's definition: the container, columns, content types and views a replay reproduces.

A whole-site migration recreates each target list container, but content copied into a list
whose custom columns, content types or views do not exist yet has nowhere to land.
:meth:`~office365.sharepoint.lists.list.List.definition` reads one off a live list (GETs only)
and this module holds what it returns, which round-trips through :meth:`ListDefinition.to_dict`
and :meth:`ListDefinition.from_dict` so a plan can be captured once and replayed later.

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
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional

from office365.runtime.schema import TypeSchema
from office365.runtime.types.odata_property import DEFINITION, PROVENANCE
from office365.sharepoint.contenttypes.content_type import ContentType
from office365.sharepoint.fields.field import Field
from office365.sharepoint.lists.base_type import is_document_library
from office365.sharepoint.views.view import View

if TYPE_CHECKING:
    from office365.sharepoint.client_context import ClientContext
    from office365.sharepoint.contenttypes.fieldlinks.field_link import FieldLink

__all__ = ["CAPTURE_COLUMNS", "SNAPSHOT_VERSION", "ContentTypeDefinition", "ListDefinition", "ViewDefinition"]

#: The shape of a definition's JSON form. The mapping is anonymous on purpose -- a reader is
#: the one place that knows which name is which member, and the dataclass is the shape -- so
#: this names "a JSON object", not "a bag of anything".
JsonObject = dict[str, Any]

#: What a definition file's ``version`` says. Version 1 spelled every column, content type and
#: view as a hand-written dataclass member; from version 2 on, each definition is the *model's*
#: own document, so a version-1 file cannot be read and :meth:`ListDefinition.from_dict` says so.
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

    def to_dict(self) -> JsonObject:
        """The definition's JSON form: the service's document, plus the links beside it."""
        return {
            "content_type": self.content_type.to_json(),
            "field_internal_names": list(self.field_internal_names),
        }

    @classmethod
    def from_dict(cls, data: JsonObject, context: "ClientContext") -> "ContentTypeDefinition":
        """Rebuild a content type's definition from :meth:`to_dict` output."""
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

    def to_dict(self) -> JsonObject:
        """The definition's JSON form: the service's document, plus the columns beside it."""
        return {"view": self.view.to_json(), "field_internal_names": list(self.field_internal_names)}

    @classmethod
    def from_dict(cls, data: JsonObject, context: "ClientContext") -> "ViewDefinition":
        """Rebuild a view's definition from :meth:`to_dict` output."""
        return cls(
            view=View(context).hydrate(data.get("view") or {}),
            field_internal_names=[name for name in data.get("field_internal_names") or [] if name],
        )

    @classmethod
    def from_view(cls, view: View, field_names: Iterable[str]) -> "ViewDefinition":
        """The definition of a live view, given its column names in display order."""
        return cls(view=view, field_internal_names=[name for name in field_names if name])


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

    def to_dict(self) -> JsonObject:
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
            "content_types": [item.to_dict() for item in self.content_types],
            "views": [item.to_dict() for item in self.views],
        }

    @classmethod
    def from_dict(cls, data: JsonObject, context: "ClientContext") -> "ListDefinition":
        """Rebuild a definition from :meth:`to_dict` output (unknown keys ignored).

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
            content_types=[ContentTypeDefinition.from_dict(item, context) for item in data.get("content_types") or []],
            views=[ViewDefinition.from_dict(item, context) for item in data.get("views") or []],
        )
