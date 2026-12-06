"""Whether a resource an ensure asked for is there afterwards, whatever the create answered.

SharePoint Online registers a column and *then* answers the create with
``SPFieldValidationException`` ("The object has been updated by another user since
it was last fetched"), and refuses a name already taken without its own collection
read necessarily listing the column. So a refusal is not evidence of failure: what
the service carries after it is. The read decides, and the refusal survives only
when the resource is really absent.
"""

from __future__ import annotations

from typing import Any

from office365.runtime.client_request_exception import ClientRequestException
from office365.runtime.client_runtime_context import ClientRuntimeContext
from office365.sharepoint.client_context import ClientContext
from office365.sharepoint.exceptions import SPFieldValidationException
from office365.sharepoint.fields.collection import FieldCollection
from office365.sharepoint.fields.field import Field
from office365.sharepoint.lists.definition import ListDefinition

from tests._scripted_transport import RoutingTransport, sharepoint

_ABSENT = {
    "http_status": 404,
    "body": {
        "error": {
            "code": "-2147024894, System.IO.FileNotFoundException",
            "message": {"value": "Field or property does not exist."},
        }
    },
}
_THE_COLUMN = {"d": {"Name": "Customer", "InternalName": "Customer"}}

# The create answered 500 for a column the service had already registered.
REGISTERED_THEN_REFUSED = {
    "http_status": 500,
    "body": {
        "error": {
            "code": "-2146232832, Microsoft.SharePoint.SPFieldValidationException",
            "message": {"value": "The object has been updated by another user since it was last fetched."},
        }
    },
}
NAME_TAKEN = {
    "http_status": 500,
    "body": {
        "error": {
            "code": "System.ArgumentException",
            "message": {"value": 'A duplicate field name "Customer" was found.'},
        }
    },
}

#: The first lookup, plus the one that decides a refused create.
READS_WHEN_REFUSED = 2


def _answering(*payloads: Any):
    """Answer the lookups in order, repeating the last answer."""
    answers = list(payloads)

    def next_payload(*_args: Any) -> Any:
        return answers.pop(0) if len(answers) > 1 else answers[0]

    return next_payload


def _ensure(*routes: tuple[str, Any]) -> tuple[ClientRuntimeContext, FieldCollection, Field, RoutingTransport]:
    transport = RoutingTransport(list(routes))
    context, _ = sharepoint(transport)
    fields = context.web.lists.get_by_title("Docs").fields
    return context, fields, fields.ensure_xml("<Field Name='Customer'/>", "Customer"), transport


def _lookups(transport: RoutingTransport) -> int:
    """How many times the column was looked up."""
    return len([url for url in transport.calls if "getByInternalNameOrTitle" in url])


def test_a_refusal_is_decided_by_presence() -> None:
    context, _, field, transport = _ensure(
        ("getByInternalNameOrTitle", _answering(_ABSENT, _THE_COLUMN)),
        ("CreateFieldAsXml", REGISTERED_THEN_REFUSED),
    )

    context.execute_query()

    assert field.is_loaded is True
    assert field.internal_name == "Customer"
    assert _lookups(transport) == READS_WHEN_REFUSED


def test_a_name_already_taken_is_the_column() -> None:
    context, _, field, transport = _ensure(
        ("getByInternalNameOrTitle", _answering(_ABSENT, _THE_COLUMN)),
        ("CreateFieldAsXml", NAME_TAKEN),
    )

    context.execute_query()

    assert field.is_loaded is True
    assert _lookups(transport) == READS_WHEN_REFUSED


def test_a_refusal_survives_only_when_absent() -> None:
    context, _, _, transport = _ensure(
        ("getByInternalNameOrTitle", _ABSENT),
        ("CreateFieldAsXml", REGISTERED_THEN_REFUSED),
    )

    try:
        context.execute_query()
    except ClientRequestException as e:
        assert isinstance(e, SPFieldValidationException)
        assert "updated by another user" in str(e)
    else:
        raise AssertionError("a column that is still absent is not an ensured column")
    assert _lookups(transport) == READS_WHEN_REFUSED


def test_a_column_already_there_is_not_created() -> None:
    context, _, field, transport = _ensure(("getByInternalNameOrTitle", _THE_COLUMN))

    context.execute_query()

    assert field.is_loaded is True
    assert not [url for url in transport.calls if "CreateFieldAsXml" in url]


# --- columns a collection carries --------------------------------------------

_SOURCE_LIST = "11111111-1111-1111-1111-111111111111"
_TARGET_LIST = "22222222-2222-2222-2222-222222222222"
_TERM_SET = "33333333-3333-3333-3333-333333333333"
_WEB_ID = "/Guid(44444444-4444-4444-4444-444444444444)/"

_TEXT = {"InternalName": "Customer", "TypeAsString": "Text", "SchemaXml": '<Field Type="Text" Name="Customer" />'}
_LOOKUP = {
    "InternalName": "RelatedItem",
    "TypeAsString": "Lookup",
    "SchemaXml": f'<Field Type="Lookup" Name="RelatedItem" List="{{{_SOURCE_LIST}}}" ShowField="Title" />',
}
_TERM = {
    "InternalName": "Topic",
    "TypeAsString": "TaxonomyFieldType",
    "SchemaXml": f'<Field Type="TaxonomyFieldType" Name="Topic"><Customization><ArrayOfProperty>'
    f"<Property><Name>TermSetId</Name><Value>{_TERM_SET}</Value></Property></ArrayOfProperty>"
    f"</Customization></Field>",
}
_EXTERNAL = {"InternalName": "Account", "TypeAsString": "BusinessData", "SchemaXml": '<Field Type="BusinessData"/>'}
_UNREAD = {"InternalName": "Ghost", "TypeAsString": "Text"}

#: What a column create, a collection read and the web's own id answered during a plan.
_PLANNED = [
    ("getByInternalNameOrTitle", _ABSENT),
    ("CreateFieldAsXml", {"http_status": 200, "body": {"d": {}}}),
    ("Fields", {"http_status": 200, "body": {"d": {"results": []}}}),
    ("$select=Id", {"http_status": 200, "body": {"d": {"Id": _WEB_ID}}}),
]


def _carried(context: ClientContext, *columns: dict[str, Any]) -> list[Field]:
    """The columns of a captured definition -- the shape a replay is handed."""
    return ListDefinition.from_json({"version": 2, "fields": list(columns)}, context).fields


def _columns(context: ClientContext, transport: RoutingTransport, *columns: dict[str, Any]) -> dict[str, str]:
    """Ask the list's fields collection to carry ``columns``, then submit what it queued."""
    fields = context.web.lists.get_by_title("Docs").fields
    refusals = {name: reason for name, reason in fields.ensure_columns(_carried(context, *columns)).items()}
    context.execute_query()
    return refusals


def _payloads(transport: RoutingTransport, marker: str) -> list[dict[str, Any]]:
    """The bodies posted to the urls containing ``marker``, in call order."""
    return [options.data["parameters"] for options in transport.requests if marker in options.url and options.data]


def test_a_lookup_is_repointed_at_the_list_it_names() -> None:
    transport = RoutingTransport(list(_PLANNED))
    context, _ = sharepoint(transport)
    context.web.lists.get_by_title("Docs").fields.ensure_columns(
        _carried(context, _LOOKUP), list_id_map={_SOURCE_LIST: _TARGET_LIST}
    )

    context.execute_query()

    (created,) = _payloads(transport, "CreateFieldAsXml")
    assert f'List="{{{_TARGET_LIST}}}"' in created["SchemaXml"]


def test_a_lookup_into_a_list_the_replay_does_not_carry_is_reported() -> None:
    transport = RoutingTransport(list(_PLANNED))
    context, _ = sharepoint(transport)

    refusals = _columns(context, transport, _LOOKUP)

    assert refusals == {
        "RelatedItem": f"it is a lookup into list {{{_SOURCE_LIST}}}, and no target list was given for it"
    }
    assert not _payloads(transport, "CreateFieldAsXml")


def test_a_column_the_capture_could_not_read_is_reported() -> None:
    transport = RoutingTransport(list(_PLANNED))
    context, _ = sharepoint(transport)

    refusals = _columns(context, transport, _EXTERNAL, _UNREAD)

    assert refusals == {
        "Account": "its values live in an external (BCS) system, which a replay cannot write",
        "Ghost": "its schema was not read, so there is nothing to replay",
    }
    assert not _payloads(transport, "CreateFieldAsXml")


def test_a_term_column_follows_the_columns_whose_read_executes_them() -> None:
    transport = RoutingTransport(list(_PLANNED))
    context, _ = sharepoint(transport)

    _columns(context, transport, _TEXT, _TERM)

    schemas = [payload["SchemaXml"] for payload in _payloads(transport, "CreateFieldAsXml")]
    # A term column is a hidden note field plus the column that binds the term set.
    assert 'Name="Customer"' in schemas[0]
    assert any('Type="Note"' in schema for schema in schemas[1:])
    assert any("TaxonomyFieldType" in schema for schema in schemas[1:])

    # The scalar create is submitted by the collection read, which therefore precedes
    # the term column's creates -- that is why the two kinds are replayed in this order.
    urls = transport.calls
    creates = [position for position, url in enumerate(urls) if "CreateFieldAsXml" in url]
    collection_read = next(position for position, url in enumerate(urls) if url.endswith("/Fields"))
    assert creates[0] < collection_read < creates[1]
