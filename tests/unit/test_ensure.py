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
from office365.sharepoint.exceptions import SPFieldValidationException
from office365.sharepoint.fields.collection import FieldCollection
from office365.sharepoint.fields.field import Field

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
