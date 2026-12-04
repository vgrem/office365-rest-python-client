from __future__ import annotations

from typing import TYPE_CHECKING, Any, List, Optional

from typing_extensions import Self

from office365.runtime.client_value_collection import ClientValueCollection
from office365.runtime.paths.resource_path import ResourcePath
from office365.runtime.queries.service_operation import ServiceOperationQuery
from office365.runtime.types.odata_property import PROVENANCE, key, odata
from office365.sharepoint.contenttypes.content_type_id import ContentTypeId
from office365.sharepoint.contenttypes.fieldlinks.collection import FieldLinkCollection
from office365.sharepoint.entity import Entity
from office365.sharepoint.entity_collection import EntityCollection
from office365.sharepoint.fields.collection import FieldCollection
from office365.sharepoint.permissions import SiteLevel, site_access
from office365.sharepoint.translation.user_resource import UserResource

if TYPE_CHECKING:
    from office365.sharepoint.workflow.associations.association import (
        WorkflowAssociation,
    )


#: Where a content type ID stops being a base type: a site-defined type appends the
#: 32 hex digits of the GUID it was created with to its parent's ID, so the two shortest
#: base types (``0x01`` Item, ``0x0101`` Document, ``0x0102`` Folder) cannot reach it.
CUSTOM_CONTENT_TYPE_ID_LENGTH = 20


def is_custom_content_type_id(string_id: Optional[str]) -> bool:
    """Whether a content type ID names a type derived from a base one.

    A content type ID is hierarchical: a derived type's ID starts with its parent's
    ([MS-WSSCAML] section 2.3.1.4) and appends the 32 hex digits of the GUID it was
    created with, while the base prefixes every site ships are short (Item ``0x01``,
    Document ``0x0101``, Folder ``0x0102``). The length is what tells them apart.

    This answers *derived*, not *defined in this site* -- a type that ships with the
    product can carry a GUID-bearing ID too (Site Page is one), so a replay reconciles a
    derived type against the target instead of assuming either answer.
    """
    return len(string_id or "") >= CUSTOM_CONTENT_TYPE_ID_LENGTH


@key("StringId")
class ContentType(Entity):
    """
    Specifies a content type.

    A named and uniquely identifiable collection of settings and fields that store metadata for individual items
    in a SharePoint list. One or more content types can be associated with a list, which restricts the contents
    to items of those types
    """

    def __str__(self):
        return self.name or self.entity_type_name

    def __repr__(self):
        return self.string_id or str(self.id) or self.entity_type_name

    @site_access(SiteLevel.MANAGE)
    def reorder_fields(self, field_names: List[str]) -> Self:
        """The ReorderFields method is called to change the order in which fields appear in a content type.

        Args:
            field_names (list[str]): Rearranges the collection of fields in the order in which field internal names are
                specified.
        """
        payload = {"fieldNames": list(field_names)}
        qry = ServiceOperationQuery(self, "ReorderFields", None, payload)
        self.context.add_query(qry)
        return self

    def set_default(self, value: bool = True) -> Self:
        """Set whether this content type is the default for its parent list.

        A list designates its default content type as the first entry of the
        list root folder's ``UniqueContentTypeOrder``. This rewrites that order
        so this (list-scoped) content type comes first; the change is submitted
        with the next ``execute_query()``.

        Args:
            value (bool): ``True`` (default) moves this content type to the
                front of the list's content type order (making it the default),
                ``False`` moves it to the end.

        Example:
            >>> list_ct = target_list.content_types.get_by_id(ct_id)
            >>> list_ct.set_default().execute_query()
        """
        from office365.sharepoint.lists.list import List

        parent = self.parent_collection.parent if self.parent_collection is not None else None
        if not isinstance(parent, List):
            raise ValueError(
                "set_default() is supported only for a list-scoped content type "
                "(for example, one obtained from list.content_types)"
            )
        target_id = self.string_id or self.id.StringValue
        if not target_id:
            raise ValueError("set_default() requires a loaded content type (missing StringId)")
        root_folder = parent.root_folder

        def _reorder(_folder: Any) -> None:
            explicit = [ct.StringValue for ct in root_folder.unique_content_type_order]
            order = explicit or [ct.StringValue for ct in root_folder.content_type_order]
            order = [content_type_id for content_type_id in order if content_type_id != target_id]
            if value:
                order.insert(0, target_id)
            else:
                order.append(target_id)
            collection = ClientValueCollection(ContentTypeId)
            for content_type_id in order:
                collection.add(ContentTypeId(StringValue=content_type_id))
            root_folder.set_property("UniqueContentTypeOrder", collection)
            root_folder.update()

        root_folder.ensure_properties(["ContentTypeOrder", "UniqueContentTypeOrder"]).after_execute(_reorder)
        return self

    @site_access(SiteLevel.MANAGE)
    def update(self, *args: Any, update_children: bool = False) -> Self:
        """Updates the content type, and any child objects  of the content type if specified,
        with any changes made to the content type.

        Args:
            update_children (bool): Specifies whether changes propagate to child objects of the content type.
        """
        super().update()
        if update_children:
            payload = {"updateChildren": update_children}
            qry = ServiceOperationQuery(self, "Update", None, payload)
            self.context.add_query(qry)
        return self

    @odata(name="ClientFormCustomFormatter")
    @property
    def client_form_custom_formatter(self) -> Optional[str]:
        return self.properties.get("ClientFormCustomFormatter", None)

    @odata(name="DisplayFormClientSideComponentId", beta=True)
    @property
    def display_form_client_side_component_id(self) -> Optional[str]:
        """
        The component ID of an SPFx Form Customizer to connect to this content type for usage with display forms.
        """
        return self.properties.get("DisplayFormClientSideComponentId", None)

    @odata(name="DisplayFormClientSideComponentProperties", beta=True)
    @property
    def display_form_client_side_component_properties(self) -> Optional[str]:
        """
        The component properties of an SPFx Form Customizer to connect to this content type for usage with display forms
        """
        return self.properties.get("DisplayFormClientSideComponentProperties", None)

    @odata(name="DisplayFormTemplateName")
    @property
    def display_form_template_name(self) -> Optional[str]:
        """
        Specifies the name of a custom display form template to use for list items that have been assigned
        the content type.
        """
        return self.properties.get("DisplayFormTemplateName", None)

    @odata(name="DisplayFormUrl")
    @property
    def display_form_url(self) -> Optional[str]:
        """
        Specifies the URL of a custom display form to use for list items that have been assigned the content type.
        """
        return self.properties.get("DisplayFormUrl", None)

    @odata(name="EditFormClientSideComponentId", beta=True)
    @property
    def edit_form_client_side_component_id(self) -> Optional[str]:
        """
        The component properties of an SPFx Form Customizer to connect to this content type for usage with edit item
            forms
        """
        return self.properties.get("EditFormClientSideComponentId", None)

    @odata(name="EditFormClientSideComponentProperties", beta=True)
    @property
    def edit_form_client_side_component_properties(self) -> Optional[str]:
        """
        The component ID of an SPFx Form Customizer to connect to this content type for usage with edit item forms
        """
        return self.properties.get("EditFormClientSideComponentProperties", None)

    @odata(name="Id")
    @property
    def id(self) -> ContentTypeId:
        """
        Specifies an identifier for the content type as specified in [MS-WSSTS] section 2.1.2.8.1.
        """
        return self.properties.get("Id", ContentTypeId())

    @odata(name="Scope", readonly=True)
    @property
    def scope(self) -> Optional[str]:
        """Specifies a server-relative path to the content type scope of the content type."""
        return self.properties.get("Scope", None)

    @odata(name="Sealed", readonly=True)
    @property
    def sealed(self) -> Optional[bool]:
        """Specifies whether the content type can be changed."""
        return self.properties.get("Sealed", None)

    @odata(name="StringId", readonly=True)
    @property
    def string_id(self) -> Optional[str]:
        """A string representation of the value of the Id"""
        return self.properties.get("StringId", None)

    @property
    def is_custom(self) -> bool:
        """Whether the type is derived from a base type rather than being one.

        A base type already exists on any target, so a replay never recreates one.
        """
        return is_custom_content_type_id(self.string_id)

    @odata(name="Name", identity=True)
    @property
    def name(self) -> Optional[str]:
        """Gets the name of the content type."""
        return self.properties.get("Name", None)

    @name.setter
    def name(self, value: str) -> None:
        """Sets the name of the content type."""
        self.set_property("Name", value)

    @odata(name="NewFormClientSideComponentProperties", beta=True)
    @property
    def new_form_client_side_component_properties(self) -> Optional[str]:
        """The component properties of an SPFx Form Customizer to connect to this content type for usage with new
        item forms"""
        return self.properties.get("NewFormClientSideComponentProperties", None)

    @odata(name="NewFormUrl")
    @property
    def new_form_url(self) -> Optional[str]:
        """Specifies the URL of a custom new form to use for list items that have been assigned the content type."""
        return self.properties.get("NewFormUrl", None)

    @odata(name="Description")
    @property
    def description(self) -> Optional[str]:
        """Gets the description of the content type."""
        return self.properties.get("Description", None)

    @description.setter
    def description(self, value: str) -> None:
        """Sets the description of the content type."""
        self.set_property("Description", value)

    @odata(name="DescriptionResource", navigation=True)
    @property
    def description_resource(self):
        """Gets the SP.UserResource object (section 3.2.5.333) for the description of this content type"""
        return self.properties.get(
            "DescriptionResource",
            UserResource(self.context, ResourcePath("DescriptionResource", self.resource_path)),
        )

    @odata(name="DocumentTemplate")
    @property
    def document_template(self) -> Optional[str]:
        """Specifies the file path to the document template (1) used for a new list item that has been assigned
        the content type.
        """
        return self.properties.get("DocumentTemplate", None)

    @odata(name="DocumentTemplateUrl", readonly=True)
    @property
    def document_template_url(self) -> Optional[str]:
        """Specifies the URL of the document template assigned to the content type."""
        return self.properties.get("DocumentTemplateUrl", None)

    @odata(name="EditFormUrl")
    @property
    def edit_form_url(self) -> Optional[str]:
        """
        Specifies the URL of a custom edit form to use for list items that have been assigned the content type.
        """
        return self.properties.get("EditFormUrl", None)

    @odata(name="Group")
    @property
    def group(self) -> Optional[str]:
        """Gets the group of the content type."""
        return self.properties.get("Group", None)

    @group.setter
    def group(self, value: str) -> None:
        """Sets the group of the content type."""
        self.set_property("Group", value)

    @odata(name="Hidden", facet=PROVENANCE)
    @property
    def hidden(self) -> Optional[bool]:
        """Specifies whether the content type is unavailable for creation or usage directly from a user interface."""
        return self.properties.get("Hidden", None)

    @odata(name="JSLink", readonly=True)
    @property
    def js_link(self) -> Optional[str]:
        """Gets or sets the JSLink for the content type custom form template"""
        return self.properties.get("JSLink", None)

    @odata(name="ReadOnly")
    @property
    def read_only(self) -> Optional[bool]:
        """Specifies whether changes to the content type properties are denied."""
        return self.properties.get("ReadOnly", None)

    @odata(name="NameResource", navigation=True)
    @property
    def name_resource(self):
        """Specifies the SP.UserResource object for the name of this content type"""
        return self.properties.get(
            "NameResource",
            UserResource(self.context, ResourcePath("NameResource", self.resource_path)),
        )

    @odata(name="SchemaXml", readonly=True)
    @property
    def schema_xml(self) -> Optional[str]:
        """Specifies the XML schema that represents the content type."""
        return self.properties.get("SchemaXml", None)

    @odata(name="Fields", navigation=True)
    @property
    def fields(self) -> FieldCollection:
        """Gets a value that specifies the collection of fields for the content type."""
        return self.properties.get(
            "Fields",
            FieldCollection(self.context, ResourcePath("Fields", self.resource_path)),
        )

    @odata(name="Parent", navigation=True)
    @property
    def parent(self) -> "ContentType":
        """Gets the parent content type of the content type."""
        return self.properties.get(
            "Parent",
            ContentType(self.context, ResourcePath("Parent", self.resource_path)),
        )

    @odata(name="FieldLinks", navigation=True)
    @property
    def field_links(self) -> FieldLinkCollection:
        """Specifies the collection of field links for the content type."""
        return self.properties.get(
            "FieldLinks",
            FieldLinkCollection(self.context, ResourcePath("FieldLinks", self.resource_path)),
        )

    @odata(name="DisplayFormTarget", beta=True)
    @property
    def display_form_target(self) -> Optional[int]:
        """Gets the DisplayFormTarget property"""
        return self.properties.get("DisplayFormTarget", None)

    @odata(name="EditFormTarget", beta=True)
    @property
    def edit_form_target(self) -> Optional[int]:
        """Gets the EditFormTarget property"""
        return self.properties.get("EditFormTarget", None)

    @odata(name="EditFormTemplateName")
    @property
    def edit_form_template_name(self) -> Optional[str]:
        """Gets the EditFormTemplateName property"""
        return self.properties.get("EditFormTemplateName", None)

    @odata(name="MobileDisplayFormUrl")
    @property
    def mobile_display_form_url(self) -> Optional[str]:
        """Gets the MobileDisplayFormUrl property"""
        return self.properties.get("MobileDisplayFormUrl", None)

    @odata(name="MobileEditFormUrl")
    @property
    def mobile_edit_form_url(self) -> Optional[str]:
        """Gets the MobileEditFormUrl property"""
        return self.properties.get("MobileEditFormUrl", None)

    @odata(name="MobileNewFormUrl")
    @property
    def mobile_new_form_url(self) -> Optional[str]:
        """Gets the MobileNewFormUrl property"""
        return self.properties.get("MobileNewFormUrl", None)

    @odata(name="NewFormClientSideComponentId", beta=True)
    @property
    def new_form_client_side_component_id(self) -> Optional[str]:
        """Gets the NewFormClientSideComponentId property"""
        return self.properties.get("NewFormClientSideComponentId", None)

    @odata(name="NewFormTarget", beta=True)
    @property
    def new_form_target(self) -> Optional[int]:
        """Gets the NewFormTarget property"""
        return self.properties.get("NewFormTarget", None)

    @odata(name="NewFormTemplateName")
    @property
    def new_form_template_name(self) -> Optional[str]:
        """Gets the NewFormTemplateName property"""
        return self.properties.get("NewFormTemplateName", None)

    @odata(name="SchemaXmlWithResourceTokens")
    @property
    def schema_xml_with_resource_tokens(self) -> Optional[str]:
        """Gets the SchemaXmlWithResourceTokens property"""
        return self.properties.get("SchemaXmlWithResourceTokens", None)

    @odata(name="WorkflowAssociations", navigation=True)
    @property
    def workflow_associations(self) -> EntityCollection[WorkflowAssociation]:
        """Gets the WorkflowAssociations property"""
        from office365.sharepoint.workflow.associations.association import (
            WorkflowAssociation,
        )

        return self.properties.get(
            "WorkflowAssociations",
            EntityCollection[WorkflowAssociation](
                self.context, WorkflowAssociation, ResourcePath("WorkflowAssociations", self.resource_path)
            ),
        )
