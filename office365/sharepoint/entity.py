from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, ClassVar, List, Optional, Union, cast

from typing_extensions import Self

from office365.runtime.auth.certificate import CertificateData
from office365.runtime.auth.client_credential import ClientCredential
from office365.runtime.auth.user_credential import UserCredential
from office365.runtime.client_object import ClientObject
from office365.runtime.client_result import ClientResult
from office365.runtime.http.url import get_absolute_url
from office365.runtime.paths.v3.entity import EntityPath
from office365.runtime.queries.delete_entity import DeleteEntityQuery
from office365.runtime.queries.update_entity import UpdateEntityQuery
from office365.runtime.verbs import verb
from office365.sharepoint.limits import Limits, limit
from office365.sharepoint.permissions import SiteLevel, site_access

if TYPE_CHECKING:
    from office365.sharepoint.client_context import ClientContext


class Entity(ClientObject):
    """SharePoint specific entity"""

    #: A SharePoint entity is addressed by ``Id`` unless the type declares its own
    #: ``@key(...)``: the v3 metadata names a key on 613 of 871 entity types and the ones
    #: it names are not always an address (``Alert`` is keyed by ``AlertFrequency``), so
    #: the declaration is still written by hand after review -- the runtime only has to
    #: honour it.
    _key: ClassVar[str] = "Id"

    def execute_query_with_incremental_retry(self, max_retry: int = 5, max_delay=None, jitter: bool = True) -> Self:
        """
        Execute query with incremental retry handling for throttling requests

        Args:
            max_retry: Maximum number of retry attempts (default: 5)
            max_delay: Optional cap on the exponential delay (seconds)
            jitter: Whether to randomize the delay (default True)

        Returns:
            self: Supports method chaining
        """
        self.context.execute_query_with_incremental_retry(max_retry, max_delay=max_delay, jitter=jitter)
        return self

    async def execute_query_with_incremental_retry_async(
        self, max_retry: int = 5, max_delay=None, jitter: bool = True
    ) -> Self:
        """Async counterpart of :meth:`execute_query_with_incremental_retry`.

        Args:
            max_retry: Maximum number of retry attempts (default: 5)
            max_delay: Optional cap on the exponential delay (seconds)
            jitter: Whether to randomize the delay (default True)

        Returns:
            self: Supports method chaining
        """
        await self.context.execute_query_with_incremental_retry_async(max_retry, max_delay=max_delay, jitter=jitter)
        return self

    @limit(Limits.BATCH_ITEMS, arg="items_per_batch")
    @site_access(SiteLevel.WRITE)
    def execute_batch(
        self,
        items_per_batch: int = Limits.BATCH_ITEMS.value,
        success_callback: Optional[Callable[[List[Union[ClientObject, ClientResult]]], None]] = None,
        max_batch_bytes: Optional[int] = None,
        concurrency: int = 1,
    ) -> Self:
        """
        Construct and submit a batch request to the server

        Args:
            items_per_batch: Number of items per batch (default: 100)
            success_callback: Callback function for successful batch execution
            max_batch_bytes: Maximum estimated batch payload size in bytes
            concurrency: Maximum number of concurrent batch requests (default 1)

        Returns:
            self: Supports method chaining
        """
        self.context.execute_batch(
            items_per_batch,
            success_callback,
            concurrency=concurrency,
            max_batch_bytes=max_batch_bytes,
        )
        return self

    @limit(Limits.BATCH_ITEMS, arg="items_per_batch")
    @site_access(SiteLevel.WRITE)
    async def execute_batch_async(
        self,
        items_per_batch: int = Limits.BATCH_ITEMS.value,
        success_callback: Optional[Callable[[List[Union[ClientObject, ClientResult]]], None]] = None,
        max_batch_bytes: Optional[int] = None,
        concurrency: int = 1,
    ) -> Self:
        """Async counterpart of :meth:`execute_batch` (awaits the context's async batch).

        Args:
            items_per_batch: Number of items per batch (default: 100)
            success_callback: Callback function for successful batch execution
            max_batch_bytes: Maximum estimated batch payload size in bytes
            concurrency: Maximum number of concurrent batch requests (default 1)

        Returns:
            self: Supports method chaining
        """
        await self.context.execute_batch_async(
            items_per_batch,
            success_callback,
            concurrency=concurrency,
            max_batch_bytes=max_batch_bytes,
        )
        return self

    def with_credentials(self, credentials: Union[UserCredential, ClientCredential]) -> Self:
        """
        Initialize authentication with user or client credentials

        Args:
            credentials: Authentication credentials

        Returns:
            self: Supports method chaining
        """
        self.context.with_credentials(credentials)
        return self

    def with_client_certificate(
        self,
        tenant: str,
        client_id: str,
        thumbprint: Optional[str] = None,
        cert_path: Optional[str] = None,
        private_key: Optional[str] = None,
        scopes: Optional[List[str]] = None,
        passphrase: Optional[str] = None,
        *,
        public_certificate: Optional[CertificateData] = None,
        use_sni: bool = False,
    ) -> Self:
        """Creates authenticated SharePoint context via certificate credentials

        Args:
            tenant (str): Tenant name
            cert_path (str or None): Path to A PEM encoded certificate private key.
            private_key (str or None): A PEM encoded certificate private key.
            thumbprint (str): Hex encoded thumbprint of the certificate (optional
                when ``public_certificate`` is given).
            client_id (str): The OAuth client id of the calling application.
            scopes (list[str] or None): Scopes requested to access a protected API (a resource)
            passphrase (str): Passphrase if the private_key is encrypted
            public_certificate: Certificate (DER/PEM bytes, inline PEM text, or a
                path) used to derive the thumbprint or, with ``use_sni``, for
                subject name/issuer authentication
            use_sni (bool): Use subject name/issuer authentication (requires the
                optional ``cryptography`` package)
        """
        self.context.with_client_certificate(
            tenant,
            client_id,
            thumbprint,
            cert_path,
            private_key,
            scopes,
            passphrase,
            public_certificate=public_certificate,
            use_sni=use_sni,
        )
        return self

    def with_username_and_password(self, tenant: str, client_id: str, username: str, password: str) -> Self:
        """Initializes a client to acquire a token via Username and password authentication flow.

        Args:
            tenant (str): Tenant name or identifier, for example: contoso.onmicrosoft.com
            client_id (str): The OAuth client id of the calling application.
            username (str): Typically, a UPN in the form of an email address
            password (str): The password
        """
        resource = get_absolute_url(self.context.base_url)
        scopes = [f"{resource}/.default"]
        self.context.authentication_context.with_username_and_password(tenant, client_id, username, password, scopes)
        return self

    @verb(role="delete", name="delete")
    @site_access(SiteLevel.WRITE)
    def delete_object(self, *, ignore_missing: bool = False) -> Self:
        """
        Delete the SharePoint entity

        Args:
            ignore_missing (bool): When True, deleting an object that no longer
                exists (HTTP 404) succeeds instead of raising
                :class:`~office365.runtime.exceptions.ObjectNotFoundException`,
                which makes cleanup idempotent.

        Returns:
            self: Supports method chaining
        """
        qry = DeleteEntityQuery(self)
        self.context.add_query(qry)
        self._tolerate_missing(ignore_missing)
        self.remove_from_parent_collection()
        return self

    @verb(role="update")
    @site_access(SiteLevel.WRITE)
    def update(self, *args: Any) -> Self:
        """
        Update the SharePoint entity

        Returns:
            self: Supports method chaining
        """
        qry = UpdateEntityQuery(self)
        self.context.add_query(qry)
        return self

    def update_properties(self, **properties: Any) -> Self:
        """
        Set one or more properties and update the SharePoint entity

        Sugar over repeated :meth:`set_property` calls followed by :meth:`update`:
        the values are deserialized exactly as :meth:`set_property` does, and the
        request stays deferred until ``execute_query()`` runs.

        It is *one* change set, and SharePoint applies an entity update as a unit -- it lands
        whole or not at all, so there is no per-property outcome to report. A refusal is the
        change set's, raised by ``execute_query()``; whether a property can be written at all
        is a predicate on the caller's side, decided from what the model declares.

        Args:
            **properties: Property names mapped to their new values. Use
                :meth:`set_property` instead for names that are not valid
                Python identifiers.

        Returns:
            self: Supports method chaining, so the write ends with ``.execute_query()``.
        """
        for name, value in properties.items():
            self.set_property(name, value)
        return self.update()

    @property
    def context(self) -> ClientContext:
        """Gets the client context associated with this object."""
        from office365.sharepoint.client_context import ClientContext

        return cast(ClientContext, self._context)

    @property
    def entity_type_name(self) -> str:
        """Get the entity type name"""
        if self._entity_type_name is None:
            self._entity_type_name = ".".join(["SP", type(self).__name__])
        return self._entity_type_name

    def set_property(self, name: str, value: Any, persist_changes: bool = True) -> Self:
        """
        Set a property value

        Args:
            name: Property name
            value: Property value
            persist_changes: Whether to persist changes

        Returns:
            self: Supports method chaining
        """
        super().set_property(name, value, persist_changes)
        if name == self._schema.key:
            if self.resource_path is None:
                if self.parent_collection:
                    self._resource_path = EntityPath(value, self.parent_collection.resource_path)
            else:
                self._resource_path.set_segment(value)
        return self
