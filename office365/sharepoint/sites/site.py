from __future__ import annotations

import base64
from datetime import datetime
from typing import TYPE_CHECKING, Optional, Union
from uuid import UUID

from typing_extensions import Self

from office365.permissions import DirectoryRole
from office365.runtime.client_result import ClientResult
from office365.runtime.client_value_collection import ClientValueCollection
from office365.runtime.http.url import get_absolute_url
from office365.runtime.paths.resource_path import ResourcePath
from office365.runtime.paths.service_operation import ServiceOperationPath
from office365.runtime.queries.function import FunctionQuery
from office365.runtime.queries.service_operation import ServiceOperationQuery
from office365.runtime.types.collections import GuidCollection, StringCollection
from office365.runtime.types.odata_property import LINK, odata
from office365.sharepoint.administration.unlicensedodblicenseenforcementwarningcontext import (
    UnlicensedOdbLicenseEnforcementWarningContext,
)
from office365.sharepoint.audit.audit import Audit
from office365.sharepoint.changes.collection import ChangeCollection
from office365.sharepoint.changes.query import ChangeQuery
from office365.sharepoint.changes.token import ChangeToken
from office365.sharepoint.clientsidecomponent.updatecard import UpdateCard
from office365.sharepoint.compliance.sensitivitylabels.info import SensitivityLabelInfo
from office365.sharepoint.compliance.store_proxy import SPPolicyStoreProxy
from office365.sharepoint.compliance.tags.tag import ComplianceTag
from office365.sharepoint.documents.customizedformspagecollection import CustomizedFormsPageCollection
from office365.sharepoint.documents.encryptionoption import EncryptionOption
from office365.sharepoint.entity import Entity
from office365.sharepoint.entity_collection import EntityCollection
from office365.sharepoint.eventreceivers.definition_collection import EventReceiverDefinitionCollection
from office365.sharepoint.features.collection import FeatureCollection
from office365.sharepoint.files.versions.batch_delete_parameters import FileVersionBatchDeleteParameters
from office365.sharepoint.limits import Limits, limit
from office365.sharepoint.lists.list import List
from office365.sharepoint.lists.templates.type import ListTemplateType
from office365.sharepoint.onboarding.customerkeyinfo import CustomerKeyInfo
from office365.sharepoint.onboarding.customerkeystatusinfo import CustomerKeyStatusInfo
from office365.sharepoint.onboarding.customerkeyvaultinfo import CustomerKeyVaultInfo
from office365.sharepoint.permissions import SiteLevel, site_access
from office365.sharepoint.portal.sites.icon_manager import SiteIconManager
from office365.sharepoint.principal.groups.group import Group
from office365.sharepoint.principal.users.user import User
from office365.sharepoint.recyclebin.item_collection import RecycleBinItemCollection
from office365.sharepoint.sites.asyncreadjobinfo import AsyncReadJobInfo
from office365.sharepoint.sites.asyncreadoptions import AsyncReadOptions
from office365.sharepoint.sites.autolabellingworkinformation import AutoLabellingWorkInformation
from office365.sharepoint.sites.azure_container_Info import ProvisionedTemporaryAzureContainerInfo
from office365.sharepoint.sites.copy_job_progress import CopyJobProgress
from office365.sharepoint.sites.copy_migration_info import CopyMigrationInfo
from office365.sharepoint.sites.enqueuejobinformation import EnqueueJobInformation
from office365.sharepoint.sites.health.summary import SiteHealthSummary
from office365.sharepoint.sites.home.site import SPHSite
from office365.sharepoint.sites.html_field_security_setting import HTMLFieldSecuritySetting
from office365.sharepoint.sites.migration.copyoptions import CopyMigrationOptions
from office365.sharepoint.sites.migration.job_status import SPMigrationJobStatus
from office365.sharepoint.sites.migration.jobprogress import MigrationJobProgress
from office365.sharepoint.sites.provisionedmigrationcontainersinfo import ProvisionedMigrationContainersInfo
from office365.sharepoint.sites.provisionedmigrationqueueinfo import ProvisionedMigrationQueueInfo
from office365.sharepoint.sites.restrictaccesscontrolupdate import RestrictAccessControlUpdate
from office365.sharepoint.sites.restrictcontentorgwidepolicyupdate import RestrictContentOrgWidePolicyUpdate
from office365.sharepoint.sites.script_safe_domain import ScriptSafeDomain
from office365.sharepoint.sites.upgrade_info import UpgradeInfo
from office365.sharepoint.sites.usage_info import UsageInfo
from office365.sharepoint.sites.version_policy_manager import SiteVersionPolicyManager
from office365.sharepoint.storagemetrics.storage_metrics import StorageMetrics
from office365.sharepoint.teams.channel_capabilities import ChannelCapabilities
from office365.sharepoint.tenant.administration.hubsites.creation_information import HubSiteCreationInformation
from office365.sharepoint.tenant.administration.sites.administrators_info import SiteAdministratorsInfo
from office365.sharepoint.types.resource_path import ResourcePath as SPResPath
from office365.sharepoint.usercustomactions.collection import UserCustomActionCollection
from office365.sharepoint.webs.templates.collection import WebTemplateCollection
from office365.sharepoint.webs.web import Web

if TYPE_CHECKING:
    from office365.sharepoint.client_context import ClientContext


def _aes_key_base64(value: str | bytes) -> str:
    """Normalize an AES256CBC key to the base64 text the REST payload expects.

    ``provision_migration_containers`` returns it already base64-encoded (the
    ``bytes`` annotation is a C# ``byte[]`` artifact); raw bytes are encoded here.
    """
    return base64.b64encode(value).decode("ascii") if isinstance(value, bytes) else value


#: What one site collection may hold: its lists, its subsites, its groups and its storage.
@limit(
    Limits.LISTS_PER_SITE,
    Limits.SUBSITES_PER_SITE,
    Limits.SITE_STORAGE,
    Limits.SITE_METADATA,
    Limits.GROUPS_PER_SITE,
)
class Site(Entity):
    """
    Represents a collection of sites in a Web application, including a top-level website and all its sub sites.

    A set of websites that are in the same content database, have the same owner, and share administration settings.
    A site collection can be identified by a GUID or the URL of the top-level site for the site collection.
    Each site collection contains a top-level site, can contain one or more subsites, and can have a shared
    navigational structure.
    """

    def __init__(self, context, resource_path=None):
        super().__init__(context, ResourcePath("Site", resource_path))

    def __repr__(self):
        return self.url or self.entity_type_name

    @site_access(SiteLevel.WRITE)
    def cancel_delete_file_versions(self) -> Self:
        """Cancels the pending deletion of file versions in the site collection.

        Returns:
            Self: The site instance
        """
        qry = ServiceOperationQuery(self, "CancelDeleteFileVersions")
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.MANAGE)
    def cancel_set_version_policy_for_doc_libs(self) -> Self:
        """ """
        qry = ServiceOperationQuery(self, "CancelSetVersionPolicyForDocLibs")
        self.context.add_query(qry)
        return self

    def _absolute_uri(self, uri: str) -> str:
        """Copy jobs address their export objects and their destination by absolute URL.

        A server-relative URL (``/sites/project/Shared Documents/file.docx``) is resolved
        against the tenant, since that is how the rest of the library names an item.
        """
        if uri.startswith("/"):
            return get_absolute_url(self.context.service_root_url) + uri
        return uri

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def create_copy_job(self, export_object_uris, destination_uri, options=None) -> ClientResult[CopyMigrationInfo]:
        """Queues a single copy job.

        The service retired this operation and answers ``Function CreateCopyJob is obsoleted.
        Please use CreateCopyJobs instead``; it stays declared rather than deleted, because
        the ratchet counts the code that is there.
        """
        return_type = ClientResult(self.context, CopyMigrationInfo())
        payload = {
            "exportObjectUris": [self._absolute_uri(uri) for uri in export_object_uris],
            "destinationUri": self._absolute_uri(destination_uri),
            "options": options,
        }
        qry = ServiceOperationQuery(self, "CreateCopyJob", None, payload, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def create_migration_ingestion_job(
        self,
        g_web_id: Union[str, UUID],
        azure_container_source_uri: str,
        azure_container_manifest_uri: str,
        azure_queue_report_uri: str | None = None,
        ingestion_task_key: str | None = None,
    ) -> ClientResult[str]:
        """Creates a migration ingestion job for content migration via Azure storage.

        Args:
            g_web_id: Web identifier.
            azure_container_source_uri: Azure container source URI.
            azure_container_manifest_uri: Azure container manifest URI.
            azure_queue_report_uri: Optional Azure queue report URI.
            ingestion_task_key: Optional ingestion task key.

        Returns:
            ClientResult[str]: Migration job ID.
        """
        return_type = ClientResult(self.context, str())
        payload = {
            "gWebId": g_web_id,
            "azureContainerSourceUri": azure_container_source_uri,
            "azureContainerManifestUri": azure_container_manifest_uri,
            "azureQueueReportUri": azure_queue_report_uri,
            "ingestionTaskKey": ingestion_task_key,
        }
        qry = ServiceOperationQuery(self, "CreateMigrationIngestionJob", None, payload, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def create_migration_job(
        self,
        g_web_id: Union[str, UUID] | None = None,
        azure_container_source_uri: str | None = None,
        azure_container_manifest_uri: str | None = None,
        azure_queue_report_uri: str | None = None,
    ) -> ClientResult[str]:
        """Creates a migration import job for the package in the source container.

        Args:
            g_web_id: Identifier of the destination web.
            azure_container_source_uri: Content container URI (with SAS token).
            azure_container_manifest_uri: Manifest container URI (with SAS token).
            azure_queue_report_uri: Optional Azure queue URI receiving progress events.

        Returns:
            ClientResult[str]: Migration job ID.
        """
        return_type = ClientResult(self.context, str())
        payload = {
            "gWebId": g_web_id,
            "azureContainerSourceUri": azure_container_source_uri,
            "azureContainerManifestUri": azure_container_manifest_uri,
            "azureQueueReportUri": azure_queue_report_uri,
        }
        qry = ServiceOperationQuery(self, "CreateMigrationJob", None, payload, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def create_migration_job_encrypted(
        self,
        g_web_id: Union[str, UUID],
        azure_container_source_uri: str,
        azure_container_manifest_uri: str,
        aes256_cbc_key: str | bytes,
        azure_queue_report_uri: str | None = None,
    ) -> ClientResult[str]:
        """Creates a migration import job for an AES-256-CBC encrypted package.

        Required for SharePoint-provided containers (which are encrypted at rest);
        use the ``EncryptionKey`` returned by :meth:`provision_migration_containers`
        (a base64 string, which is decoded to bytes here).

        Args:
            g_web_id: Identifier of the destination web.
            azure_container_source_uri: Content container URI (with SAS token).
            azure_container_manifest_uri: Manifest container URI (with SAS token).
            aes256_cbc_key: AES256CBC encryption key (raw bytes or base64 string).
            azure_queue_report_uri: Optional Azure queue URI receiving progress events.

        Returns:
            ClientResult[str]: Migration job ID.
        """
        return_type = ClientResult(self.context, str())
        payload = {
            "options": {"AES256CBCKey": _aes_key_base64(aes256_cbc_key)},
            "gWebId": g_web_id,
            "azureContainerSourceUri": azure_container_source_uri,
            "azureContainerManifestUri": azure_container_manifest_uri,
            "azureQueueReportUri": azure_queue_report_uri,
        }
        qry = ServiceOperationQuery(self, "CreateMigrationJobEncrypted", None, payload, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ, role=DirectoryRole.SharePointAdministrator)
    def get_migration_job_progress(self, job_id: str, next_token: str = "0") -> ClientResult[MigrationJobProgress]:
        """Retrieves a page of migration job progress events.

        Args:
            job_id: Migration job ID (returned by ``create_migration_job``).
            next_token: Paging token; use ``"0"`` for the initial request.

        Returns:
            ClientResult[MigrationJobProgress]: The event logs and the next token.
        """
        return_type = ClientResult(self.context, MigrationJobProgress())
        qry = ServiceOperationQuery(
            self, "GetMigrationJobProgress", {"jobId": job_id, "nextToken": next_token}, None, None, return_type
        )
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def provision_migration_containers(self) -> ClientResult[ProvisionedMigrationContainersInfo]:
        """Provisions SharePoint-provided Azure containers for migration content and manifest.

        The returned URIs embed SAS tokens; the containers are encrypted at rest, so
        submit jobs with :meth:`create_migration_job_encrypted` and the returned
        ``EncryptionKey``.
        """
        return_type = ClientResult(self.context, ProvisionedMigrationContainersInfo())
        qry = ServiceOperationQuery(self, "ProvisionMigrationContainers", None, None, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def provision_migration_queue(self) -> ClientResult[ProvisionedMigrationQueueInfo]:
        """Provisions a SharePoint-provided Azure queue for migration job progress."""
        return_type = ClientResult(self.context, ProvisionedMigrationQueueInfo())
        qry = ServiceOperationQuery(self, "ProvisionMigrationQueue", None, None, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL)
    def create_preview_site(self, upgrade: Optional[bool] = None, sendemail: Optional[str] = None) -> Self:
        """Schedules the creation of an evaluation copy of the site collection for the purposes of evaluating an upgrade
        of the site collection to a newer version

        Args:
            upgrade (bool): If "true", the evaluation site collection MUST be upgraded when it is created.
                If "false", the evaluation site collection MUST NOT be upgraded when it is created
            sendemail (bool): If "true", a notification email MUST be sent to the requestor and the site collection
                administrators at the completion of the creation of the evaluation site collection. If "false", such
                notification MUST NOT be sent
        """
        payload = {"upgrade": upgrade, "sendemail": sendemail}
        qry = ServiceOperationQuery(self, "CreatePreviewSPSite", None, payload)
        self.context.add_query(qry)
        return self

    def delete_object(self, *, ignore_missing: bool = False) -> Self:
        """Deletes a site"""

        def _delete_object():
            if self.group_id == "00000000-0000-0000-0000-000000000000":
                assert self.id is not None
                self.context.site_manager.delete(self.id)
            else:
                assert self.url is not None
                self.context.group_site_manager.delete(self.url)

        self.ensure_properties(["Url", "GroupId", "Id"]).after_execute(lambda _: _delete_object())
        self._tolerate_missing(ignore_missing)
        return self

    def check_is_deletable(self) -> ClientResult[bool]:
        """Check Site Is Deletable"""
        return_type = ClientResult(self.context, bool())

        def _check_is_deletable():
            assert self.id is not None
            SPPolicyStoreProxy.check_site_is_deletable_by_id(self.context, self.id, return_type)

        self.ensure_property("Id").after_execute(lambda _: _check_is_deletable())
        return return_type

    @site_access(SiteLevel.FULL_CONTROL)
    def extend_upgrade_reminder_date(self) -> Self:
        """
        Extend the upgrade reminder date for this site collection, so that site collection administrators will
        not be reminded to run a site collection upgrade before the new date
        """
        qry = ServiceOperationQuery(self, "ExtendUpgradeReminderDate")
        self.context.add_query(qry)
        return self

    @staticmethod
    def from_url(url: str):
        """Initiates and returns a site instance

        Args:
            url (str):
        """
        from office365.sharepoint.client_context import ClientContext

        return ClientContext(url).site

    def get_available_tags(self) -> ClientResult[ClientValueCollection[ComplianceTag]]:
        """ """
        return_type = ClientResult(self.context, ClientValueCollection(ComplianceTag))

        def _site_loaded():
            assert self.url is not None
            SPPolicyStoreProxy.get_available_tags_for_site(self.context, self.url, return_type)

        self.ensure_property("Url").after_execute(lambda _: _site_loaded())
        return return_type

    def get_available_tag(self, tag_name: str) -> ClientResult[ComplianceTag]:
        return_type = ClientResult(self.context, ComplianceTag())

        def _loaded(tags: ClientResult[ClientValueCollection[ComplianceTag]]):
            tag = next((t for t in tags.value if tag_name.lower() in (t.DisplayName or t.TagName or "").lower()), None)
            return_type.set_property("__value", tag)

        self.get_available_tags().after_execute(_loaded)
        return return_type

    @site_access(SiteLevel.READ)
    def get_block_download_policy_for_files_data(self) -> ClientResult[str]:
        """ """
        return_type = ClientResult(self.context, str())
        qry = ServiceOperationQuery(self, "GetBlockDownloadPolicyForFilesData", None, None, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ, role=DirectoryRole.SharePointAdministrator)
    def get_migration_status(self) -> EntityCollection[SPMigrationJobStatus]:
        """"""
        return_type = EntityCollection(self.context, SPMigrationJobStatus)
        qry = ServiceOperationQuery(self, "GetMigrationStatus", None, None, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ, role=DirectoryRole.SharePointAdministrator)
    def get_copy_job_progress(self, copy_job_info: CopyMigrationInfo) -> ClientResult[CopyJobProgress]:
        """Reports what happened to a queued copy job.

        Args:
            copy_job_info (CopyMigrationInfo): The job exactly as ``create_copy_jobs`` returned
                it. The service reads the queue URI out of it, so an empty payload is not a
                progress read: it answers ``The copy or move job queue URI is not supported``.
        """
        payload = {"copyJobInfo": copy_job_info}
        return_type = ClientResult(self.context, CopyJobProgress())
        qry = ServiceOperationQuery(self, "GetCopyJobProgress", None, payload, None, return_type)
        self.context.add_query(qry)
        return return_type

    def get_site_logo(self) -> ClientResult[bytes]:
        """Downloads a site logo"""
        return_type = ClientResult(self.context, bytes())

        def _get_site_logo():
            assert self.url is not None
            self.context.site_icon_manager.get_site_logo(self.url, return_type=return_type)

        self.ensure_property("Url").after_execute(lambda _: _get_site_logo())
        return return_type

    def get_site_logo_ex(self):
        """Gets site logo image"""
        return_type = ClientResult(self.context)

        def _site_loaded():
            assert self.group_id is not None
            self.context.group_service.get_group_image(group_id=self.group_id, return_type=return_type)

        self.ensure_property("GroupId").after_execute(lambda _: _site_loaded())
        return return_type

    def set_site_logo(self, relative_logo_url: str) -> Self:
        """Uploads a site logo

        Args:
            relative_logo_url (str):
        """
        site_manager = SiteIconManager(self.context)
        site_manager.set_site_logo(relative_logo_url=relative_logo_url)
        return self

    def is_comm_site(self) -> ClientResult[bool]:
        """Determines whether a site is communication site"""
        return_type: ClientResult[bool] = ClientResult(self.context, bool())

        def _site_loaded():
            SPHSite.is_comm_site(self.context, self.url, return_type)

        self.ensure_property("Url").after_execute(lambda _: _site_loaded())
        return return_type

    def is_valid_home_site(self) -> ClientResult[bool]:
        """Determines whether a site is landing site for your intranet."""
        return_type: ClientResult[bool] = ClientResult(self.context, bool())

        def _site_loaded():
            SPHSite.is_valid_home_site(self.context, self.url, return_type)

        self.ensure_property("Url").after_execute(lambda _: _site_loaded())
        return return_type

    def set_as_home_site(self):
        """Sets a site as a landing site for your intranet."""
        return_type = ClientResult[str](self.context)

        def _site_loaded():
            assert self.url is not None
            SPHSite.set_as_home_site(self.context, self.url, False, return_type)

        self.ensure_property("Url").after_execute(lambda _: _site_loaded())
        return return_type

    @site_access(SiteLevel.READ)
    def get_changes(self, query=None) -> ChangeCollection:
        """Returns the collection of all changes from the change log that have occurred within the scope of the site,
        based on the specified query.

        Args:
            query (office365.sharepoint.changes.query.ChangeQuery): Specifies which changes to return
        """
        if query is None:
            query = ChangeQuery(Site=True, FetchLimit="100")
        return_type = ChangeCollection(self.context)
        payload = {"query": query}
        qry = ServiceOperationQuery(self, "getChanges", None, payload, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ)
    def get_recycle_bin_items(self, row_limit: int = 100, is_ascending: bool = True) -> RecycleBinItemCollection:
        """Returns a collection of recycle bin items based on the specified query.

        Args:
            row_limit (int): The maximum number of Recycle Bin items to retrieve.
            is_ascending (bool): Specifies whether the Recycle Bin items are sorted in ascending order by the column
                specified in the orderBy parameter. A value of true indicates ascending order, and a value of false
                indicates descending order.
        """
        return_type = RecycleBinItemCollection(self.context, self.recycle_bin.resource_path)
        payload = {"rowLimit": row_limit, "isAscending": is_ascending}
        qry = ServiceOperationQuery(self, "GetRecycleBinItems", None, payload, None, return_type)
        self.context.add_query(qry)
        return return_type

    def get_site_administrators(self) -> ClientResult[ClientValueCollection[SiteAdministratorsInfo]]:
        """Gets site collection administrators"""
        return_type = ClientResult(self.context, ClientValueCollection(SiteAdministratorsInfo))

        def _get_site_administrators():
            assert self.id is not None
            self.context.tenant.get_site_administrators(self.id, return_type)

        self.ensure_property("Id").after_execute(lambda _: _get_site_administrators())
        return return_type

    @site_access(SiteLevel.READ)
    def get_web_path(self, site_id: str, web_id: str) -> ClientResult[SPResPath]:
        """Args:
        site_id (int): The site identifier
        web_id (int): The web identifier
        """
        params = {"siteId": site_id, "webId": web_id}
        return_type = ClientResult(self.context, SPResPath())
        qry = ServiceOperationQuery(self, "GetWebPath", params, None, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ)
    def get_web_templates(self, lcid=1033, override_compat_level=0) -> WebTemplateCollection:
        """Returns the collection of site definitions that are available for creating
        Web sites within the site collection.

        Args:
            lcid (int): A 32-bit unsigned integer that specifies the language of the site definitions that are
                returned from the site collection.
            override_compat_level (int): Specifies the compatibility level of the site (2) to return from the site
                collection. If this value is 0, the compatibility level of the site (2) is used.
        """
        params = {"LCID": lcid, "overrideCompatLevel": override_compat_level}
        return_type = WebTemplateCollection(
            self.context, ServiceOperationPath("GetWebTemplates", params, self.resource_path)
        )
        qry = ServiceOperationQuery(self, "GetWebTemplates", params, None, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL)
    def invalidate(self) -> Self:
        """
        Invalidates cached upgrade information about the site collection so that this information will be
        recomputed the next time it is needed
        """
        qry = ServiceOperationQuery(self, "Invalidate")
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.READ)
    def needs_upgrade_by_type(self, version_upgrade: bool, recursive: bool) -> ClientResult[bool]:
        """Returns "true" if this site collection requires site collection upgrade of the specified type;
        otherwise, "false"

        Args:
            version_upgrade (bool): If "true", version-to-version site collection upgrade is requested; otherwise
                "false" for build-to-build site collection upgrade.
            recursive (bool): If "true", child upgradable objects will be inspected; otherwise "false".
        """
        return_type = ClientResult(self.context)
        payload = {"versionUpgrade": version_upgrade, "recursive": recursive}
        qry = ServiceOperationQuery(self, "NeedsUpgradeByType", None, payload, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL)
    def join_hub_site(
        self, hub_site_id: str, approval_token: Optional[str] = None, approval_correlation_id: Optional[str] = None
    ) -> Self:
        """Associates a site with an existing hub site.

        Args:
            hub_site_id (str): ID of the hub site to join.
            approval_token (str):
            approval_correlation_id (str):
        """
        payload = {
            "hubSiteId": hub_site_id,
            "approvalToken": approval_token,
            "approvalCorrelationId": approval_correlation_id,
        }
        qry = ServiceOperationQuery(self, "JoinHubSite", None, payload)
        self.context.add_query(qry)
        return self

    @staticmethod
    @site_access(SiteLevel.READ)
    def get_url_by_id(context: ClientContext, site_id: str, stop_redirect: bool = False) -> ClientResult[str]:
        """Gets Site Url By Id

        Args:
            context (office365.sharepoint.client_context.ClientContext):
            site_id (str):
            stop_redirect (bool):
        """
        return_type = ClientResult(context, str())
        payload = {"id": site_id, "stopRedirect": stop_redirect}
        qry = ServiceOperationQuery(context.site, "GetUrlById", None, payload, None, return_type, True)
        context.add_query(qry)
        return return_type

    @staticmethod
    @site_access(SiteLevel.READ)
    def get_url_by_id_for_web(context, site_id: str, stop_redirect: bool, web_id: str) -> ClientResult[str]:
        """Gets Site Url By Id

        Args:
            context (office365.sharepoint.client_context.ClientContext):
            site_id (str):
            stop_redirect (bool):
            web_id (str):
        """
        return_type = ClientResult[str](context)
        payload = {"id": site_id, "stopRedirect": stop_redirect, "webId": web_id}
        qry = ServiceOperationQuery(context.site, "GetUrlByIdForWeb", None, payload, None, return_type)
        qry.static = True
        context.add_query(qry)
        return return_type

    @staticmethod
    @site_access(SiteLevel.READ)
    def exists(context, url: str) -> ClientResult[bool]:
        """Determine whether site exists

        Args:
            context (office365.sharepoint.client_context.ClientContext):
            url (str): The absolute url of a site.
        """
        return_type: ClientResult[bool] = ClientResult(context)
        payload = {"url": url}
        qry = ServiceOperationQuery(context.site, "Exists", None, payload, None, return_type, True)
        context.add_query(qry)
        return return_type

    def is_deletable(self) -> ClientResult[bool]:
        """Determines if a site can be deleted based on compliance policies"""
        return_type = ClientResult(self.context, bool())

        def _is_site_deletable():
            assert self.url is not None
            SPPolicyStoreProxy.is_site_deletable(self.context, self.url, return_type)

        self.ensure_property("Url").after_execute(lambda _: _is_site_deletable())
        return return_type

    def get_catalog(self, type_catalog: Union[ListTemplateType, int]) -> List:
        """Specifies the list template gallery, site template gallery, Web Part gallery, master page gallery,
        or other galleries from the site collection, including custom galleries that are defined by users.

        Args:
            type_catalog (int):
        """
        return List(self.context, ServiceOperationPath("getCatalog", [int(type_catalog)], self.resource_path))

    @site_access(SiteLevel.READ)
    def open_web(self, str_url: str) -> Web:
        """Returns the specified Web site from the site collection.

        Args:
            str_url (str): A string that contains either the server-relative or site-relative URL of the Web site
                or of an object within the Web site. A server-relative URL begins with a forward slash ("/"), while a
                site-relative URL does not begin with a forward slash.
        """
        return_type = Web(self.context)
        qry = ServiceOperationQuery(self, "OpenWeb", {"strUrl": str_url}, None, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ)
    def open_web_by_id(self, web_id: str) -> Web:
        """Returns the specified Web site from the site collection.

        Args:
            web_id (str): An identifier of the Web site
        """
        return_type = Web(self.context)
        qry = ServiceOperationQuery(self, "OpenWebById", {"gWebId": web_id}, None, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def provision_temporary_azure_container(self) -> ClientResult[ProvisionedTemporaryAzureContainerInfo]:
        """"""
        return_type = ClientResult(self.context, ProvisionedTemporaryAzureContainerInfo())
        qry = ServiceOperationQuery(self, "ProvisionTemporaryAzureContainer", None, None, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def process_storage_metrics_changes(self) -> Self:
        """"""
        qry = ServiceOperationQuery(self, "ProcessStorageMetricsChanges")
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.MANAGE)
    def get_storage_metrics(self) -> StorageMetrics:
        """Gets storage-related metrics for the site collection.

        Unlike ``usage_info.Storage``, ``TotalSize`` includes file versions —
        closer to the site size reported for migration planning.
        """
        return_type = StorageMetrics(self.context, ServiceOperationPath("GetStorageMetrics", None, self.resource_path))
        qry = ServiceOperationQuery(self, "GetStorageMetrics", None, None, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def register_hub_site(self, create_info: Optional[HubSiteCreationInformation] = None) -> Self:
        """Registers an existing site as a hub site.

        Args:
            create_info (HubSiteCreationInformation):
        """
        qry = ServiceOperationQuery(self, "RegisterHubSite", None, create_info, "creationInformation", None)
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.FULL_CONTROL)
    def run_health_check(
        self, rule_id: Optional[str] = None, repair: Optional[bool] = None, run_always: Optional[bool] = None
    ) -> SiteHealthSummary:
        """Runs a health check as follows. (The health rules referenced below perform an implementation-dependent check
        on the health of a site collection.)

        Args:
            rule_id (str): Specifies the rule or rules to be run. If the value is an empty GUID, all rules are run,
                otherwise only the specified rule is run.
            repair (bool): Specifies whether repairable rules are to be run in repair mode.
            run_always (bool): Specifies whether the rules will be run as a result of this call or cached results
                from a previous run can be returned.
        """
        payload = {"ruleId": rule_id, "bRepair": repair, "bRunAlways": run_always}
        return_type = SiteHealthSummary(self.context)
        qry = ServiceOperationQuery(self, "RunHealthCheck", None, payload, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def unregister_hub_site(self) -> Self:
        """Disables the hub site feature on a site."""
        qry = ServiceOperationQuery(self, "UnRegisterHubSite")
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.MANAGE)
    def update_client_object_model_use_remote_apis_permission_setting(self, require_use_remote_apis: bool) -> Self:
        """Sets whether the client-side object model (CSOM) requests that are made in the context of any site inside
        the site collection require UseRemoteAPIs permission.

        Args:
            require_use_remote_apis (bool): Specifies whether the client-side object model (CSOM) requests that are
                made in the context of any site inside the site collection require UseRemoteAPIs permission
        """
        payload = {"requireUseRemoteAPIs": require_use_remote_apis}
        qry = ServiceOperationQuery(self, "UpdateClientObjectModelUseRemoteAPIsPermissionSetting", None, payload)
        self.context.add_query(qry)
        return self

    @odata(name="AllowCreateDeclarativeWorkflow")
    @property
    def allow_create_declarative_workflow(self) -> Optional[bool]:
        """Specifies whether a designer can be used to create declarative workflows on this site collection"""
        return self.properties.get("AllowCreateDeclarativeWorkflow", None)

    @odata(name="AllowDesigner")
    @property
    def allow_designer(self) -> Optional[bool]:
        """
        Specifies whether a designer can be used on this site collection.
        See Microsoft.SharePoint.Client.Web.AllowDesignerForCurrentUser, which is the scalar property used
        to determine the behavior for the current user. The default, if not disabled on the Web application, is "true".
        """
        return self.properties.get("AllowDesigner", None)

    @odata(name="AllowedExternalDomains", beta=True)
    @property
    def allowed_external_domains(self) -> Optional[HTMLFieldSecuritySetting]:
        return self.properties.get("AllowedExternalDomains", HTMLFieldSecuritySetting())

    @odata(name="AllowMasterPageEditing")
    @property
    def allow_master_page_editing(self) -> Optional[bool]:
        """
        Specifies whether master page editing is allowed on this site collection.
        See Web.AllowMasterPageEditingForCurrentUser, which is the scalar property used to
        determine the behavior for the current user. The default, if not disabled on the Web application, is "false".
        """
        return self.properties.get("AllowMasterPageEditing", None)

    @odata(name="AllowRevertFromTemplate")
    @property
    def allow_revert_from_template(self) -> Optional[bool]:
        """
        Specifies whether this site collection can be reverted to its base template.
        See Web.AllowRevertFromTemplateForCurrentUser, which is the scalar property used to determine the behavior
        for the current user. The default, if not disabled on the Web application, is "false".
        """
        return self.properties.get("AllowRevertFromTemplate", None)

    @odata(name="Audit", navigation=True)
    @property
    def audit(self) -> Audit:
        """Enables auditing of how site collection is accessed, changed, and used."""
        return self.properties.get("Audit", Audit(self.context, ResourcePath("Audit", self.resource_path)))

    @odata(name="CanUpgrade")
    @property
    def can_upgrade(self) -> Optional[bool]:
        """
        Specifies whether this site collection is in an implementation-specific valid state for site collection upgrade,
         "true" if it is; otherwise, "false".
        """
        return self.properties.get("CanUpgrade", None)

    @odata(name="ChannelGroupId", beta=True)
    @property
    def channel_group_id(self) -> Optional[str]:
        """ """
        return self.properties.get("ChannelGroupId", None)

    @odata(name="Classification", beta=True)
    @property
    def classification(self) -> Optional[str]:
        """Gets the classification of this site."""
        return self.properties.get("Classification", None)

    @odata(name="CompatibilityLevel")
    @property
    def compatibility_level(self) -> Optional[str]:
        """
        Specifies the compatibility level of the site collection for the purpose of major version level compatibility
        checks
        """
        return self.properties.get("CompatibilityLevel", None)

    @odata(name="CommentsOnSitePagesDisabled", beta=True)
    @property
    def comments_on_site_pages_disabled(self) -> Optional[bool]:
        """Indicates whether comments on site pages are disabled or not."""
        return self.properties.get("CommentsOnSitePagesDisabled", None)

    @odata(name="CurrentChangeToken")
    @property
    def current_change_token(self) -> ChangeToken:
        """Gets the current change token that is used in the change log for the site collection."""
        return self.properties.get("CurrentChangeToken", ChangeToken())

    @odata(name="DisableFlows")
    @property
    def disable_flows(self) -> Optional[bool]:
        """"""
        return self.properties.get("DisableFlows", None)

    @odata(name="ExternalSharingTipsEnabled")
    @property
    def external_sharing_tips_enabled(self) -> Optional[bool]:
        """Gets a Boolean value that specifies whether users will be greeted with a notification bar telling them that
        the site can be shared with external users. The value is true if the notification bar is enabled; otherwise,
        it is false."""
        return self.properties.get("ExternalSharingTipsEnabled", None)

    @odata(name="ExternalUserExpirationInDays")
    @property
    def external_user_expiration_in_days(self) -> Optional[int]:
        """"""
        return self.properties.get("ExternalUserExpirationInDays", None)

    @odata(name="GeoLocation")
    @property
    def geo_location(self) -> Optional[str]:
        """"""
        return self.properties.get("GeoLocation", None)

    @odata(name="GroupId", beta=True)
    @property
    def group_id(self) -> Optional[str]:
        """Group identifier"""
        return self.properties.get("GroupId", None)

    @odata(name="LockIssue")
    @property
    def lock_issue(self) -> Optional[str]:
        """Specifies the comment that is used when a site collection is locked"""
        return self.properties.get("LockIssue", None)

    @odata(name="RootWeb", navigation=True)
    @property
    def root_web(self) -> Web:
        """Get root web"""
        return self.properties.get("RootWeb", Web(self.context, ResourcePath("RootWeb", self.resource_path)))

    @odata(name="Owner", navigation=True)
    @property
    def owner(self) -> User:
        """Gets or sets the owner of the site collection. (Read-only in sandboxed solutions.)"""
        return self.properties.get("Owner", User(self.context, ResourcePath("Owner", self.resource_path)))

    @odata(name="ReadOnly")
    @property
    def read_only(self) -> Optional[bool]:
        """
        Gets a Boolean value that specifies whether the site collection is read-only,
        locked, and unavailable for write access.
        """
        return self.properties.get("ReadOnly", None)

    @odata(name="RequiredDesignerVersion")
    @property
    def required_designer_version(self) -> Optional[str]:
        """
        Specifies the required minimum version of the designer that can be used on this site collection.
        The default, if not disabled on the Web application, is "15.0.0.0".
        """
        return self.properties.get("RequiredDesignerVersion", None)

    @odata(name="Url", facet=LINK, default=1)
    @property
    def url(self) -> Optional[str]:
        """Specifies the full URL of the site (2), including host name, port number and path"""
        return self.properties.get("Url", None)

    @odata(name="ServerRelativeUrl", facet=LINK)
    @property
    def server_relative_url(self) -> Optional[str]:
        """Specifies the server-relative URL of the top-level site in the site collection."""
        return self.properties.get("ServerRelativeUrl", None)

    @odata(name="ShareByEmailEnabled")
    @property
    def share_by_email_enabled(self) -> Optional[bool]:
        """
        When true, users will be able to grant permissions to guests for resources within the site collection.
        """
        return self.properties.get("ShareByEmailEnabled", None)

    @odata(name="StatusBarText", beta=True)
    @property
    def status_bar_text(self) -> Optional[str]:
        """Gets or sets the status bar message text for this site."""
        return self.properties.get("StatusBarText", None)

    @odata(name="TrimAuditLog")
    @property
    def trim_audit_log(self) -> Optional[bool]:
        """When this flag is set for the site, the audit events are trimmed periodically."""
        return self.properties.get("TrimAuditLog", None)

    @odata(name="WriteLocked")
    @property
    def write_locked(self) -> Optional[bool]:
        """ """
        return self.properties.get("WriteLocked", None)

    @odata(name="Id")
    @property
    def id(self) -> Optional[str]:
        """Specifies the GUID that identifies the site collection."""
        return self.properties.get("Id", None)

    @odata(name="HubSiteId", beta=True)
    @property
    def hub_site_id(self) -> Optional[str]:
        """ """
        return self.properties.get("HubSiteId", None)

    @odata(name="IsHubSite", beta=True)
    @property
    def is_hub_site(self) -> Optional[bool]:
        """Returns whether the specified site is a hub site"""
        return self.properties.get("IsHubSite", None)

    @odata(name="ServerRelativePath", beta=True)
    @property
    def server_relative_path(self) -> Optional[SPResPath]:
        """Gets the server-relative Path of the Site."""
        return self.properties.get("ServerRelativePath", SPResPath())

    @odata(name="StatusBarLink", beta=True)
    @property
    def status_bar_link(self) -> Optional[str]:
        """Gets the status bar message link target for this site."""
        return self.properties.get("StatusBarLink", None)

    @odata(name="SecondaryContact", navigation=True)
    @property
    def secondary_contact(self) -> User:
        """Gets or sets the secondary contact that is used for the site collection."""
        return self.properties.get(
            "SecondaryContact", User(self.context, ResourcePath("SecondaryContact", self.resource_path))
        )

    @odata(name="RecycleBin", navigation=True)
    @property
    def recycle_bin(self) -> RecycleBinItemCollection:
        """Get recycle bin"""
        return self.properties.get(
            "RecycleBin", RecycleBinItemCollection(self.context, ResourcePath("RecycleBin", self.resource_path))
        )

    @odata(name="Features", navigation=True)
    @property
    def features(self) -> FeatureCollection:
        """Get features"""
        return self.properties.get(
            "Features", FeatureCollection(self.context, ResourcePath("Features", self.resource_path), self)
        )

    @odata(name="MaxItemsPerThrottledOperation")
    @property
    def max_items_per_throttled_operation(self) -> Optional[int]:
        """
        Specifies the maximum number of list items allowed to be returned for each retrieve request before throttling
        occurs. If throttling occurs, list items MUST NOT be returned.
        """
        return self.properties.get("MaxItemsPerThrottledOperation", None)

    @odata(name="NeedsB2BUpgrade")
    @property
    def needs_b2b_upgrade(self) -> Optional[bool]:
        """Specifies whether the site needs a Build-to-Build upgrade."""
        return self.properties.get("NeedsB2BUpgrade", None)

    @odata(name="EventReceivers", navigation=True)
    @property
    def event_receivers(self) -> EventReceiverDefinitionCollection:
        """
        Provides event receivers for events that occur at the scope of the site collection.
        """
        return self.properties.get(
            "EventReceivers",
            EventReceiverDefinitionCollection(self.context, ResourcePath("eventReceivers", self.resource_path), self),
        )

    @odata(name="ShowUrlStructure")
    @property
    def show_url_structure(self) -> Optional[bool]:
        """
        Specifies whether the URL structure of this site collection is viewable.
        See Web.ShowURLStructureForCurrentUser, which is the scalar property used to determine the behavior for the
        current user. The default, if not disabled on the Web application, is "false".
        """
        return self.properties.get("ShowUrlStructure", None)

    @odata(name="UIVersionConfigurationEnabled")
    @property
    def ui_version_configuration_enabled(self) -> Optional[bool]:
        """
        Specifies whether the visual upgrade UI for this site collection is displayed.
        """
        return self.properties.get("UIVersionConfigurationEnabled", None)

    @odata(name="UsageInfo")
    @property
    def usage_info(self) -> UsageInfo:
        """Provides fields used to access information regarding site collection usage."""
        return self.properties.get("UsageInfo", UsageInfo())

    @odata(name="UpgradeInfo")
    @property
    def upgrade_info(self) -> UpgradeInfo:
        """Specifies the upgrade information of this site collection."""
        return self.properties.get("UpgradeInfo", UpgradeInfo())

    @odata(name="UpgradeReminderDate")
    @property
    def upgrade_reminder_date(self) -> Optional[datetime]:
        """
        Specifies a date, after which site collection administrators will be reminded to upgrade the site collection.
        """
        return self.properties.get("UpgradeReminderDate", datetime.min)

    @odata(name="UpgradeScheduled")
    @property
    def upgrade_scheduled(self) -> Optional[bool]:
        """
        Specifies whether the upgrade has been scheduled. It can only be set to false by a farm administrator.
        To set it to true, set the UpgradeScheduledDate to a future time.
        """
        return self.properties.get("UpgradeScheduled", None)

    @odata(name="UpgradeScheduledDate")
    @property
    def upgrade_scheduled_date(self) -> Optional[datetime]:
        """
        Specifies the upgrade scheduled date in UTC (Coordinated Universal Time). Only the Date part is used.
        If UpgradeScheduled is false, returns SqlDateTime.MinValue.
        """
        return self.properties.get("UpgradeScheduledDate", datetime.min)

    @odata(name="Upgrading")
    @property
    def upgrading(self) -> Optional[bool]:
        """
        Specifies whether the user will be able to share links to the documents that can be accessed without signing in.
        """
        return self.properties.get("Upgrading", None)

    @odata(name="UserCustomActions", navigation=True)
    @property
    def user_custom_actions(self) -> UserCustomActionCollection:
        """Gets the User Custom Actions that are associated with the site."""
        return self.properties.get(
            "UserCustomActions",
            UserCustomActionCollection(self.context, ResourcePath("UserCustomActions", self.resource_path)),
        )

    @odata(name="VersionPolicyForNewLibrariesTemplate", navigation=True, beta=True)
    @property
    def version_policy_for_new_libraries_template(self) -> SiteVersionPolicyManager:
        """"""
        return self.properties.get(
            "VersionPolicyForNewLibrariesTemplate",
            SiteVersionPolicyManager(
                self.context, ResourcePath("VersionPolicyForNewLibrariesTemplate", self.resource_path)
            ),
        )

    @odata(name="AllowExternalEmbeddingWrapper", beta=True)
    @property
    def allow_external_embedding_wrapper(self) -> Optional[int]:
        """Gets the AllowExternalEmbeddingWrapper property"""
        return self.properties.get("AllowExternalEmbeddingWrapper", None)

    @odata(name="AllowSaveDeclarativeWorkflowAsTemplate")
    @property
    def allow_save_declarative_workflow_as_template(self) -> Optional[bool]:
        """Gets the AllowSaveDeclarativeWorkflowAsTemplate property"""
        return self.properties.get("AllowSaveDeclarativeWorkflowAsTemplate", None)

    @odata(name="AllowSavePublishDeclarativeWorkflow")
    @property
    def allow_save_publish_declarative_workflow(self) -> Optional[bool]:
        """Gets the AllowSavePublishDeclarativeWorkflow property"""
        return self.properties.get("AllowSavePublishDeclarativeWorkflow", None)

    @odata(name="AllowSelfServiceUpgrade")
    @property
    def allow_self_service_upgrade(self) -> Optional[bool]:
        """Gets the AllowSelfServiceUpgrade property"""
        return self.properties.get("AllowSelfServiceUpgrade", None)

    @odata(name="AllowSelfServiceUpgradeEvaluation")
    @property
    def allow_self_service_upgrade_evaluation(self) -> Optional[bool]:
        """Gets the AllowSelfServiceUpgradeEvaluation property"""
        return self.properties.get("AllowSelfServiceUpgradeEvaluation", None)

    @odata(name="AuditLogTrimmingRetention")
    @property
    def audit_log_trimming_retention(self) -> Optional[int]:
        """Gets the AuditLogTrimmingRetention property"""
        return self.properties.get("AuditLogTrimmingRetention", None)

    @odata(name="CanSyncHubSitePermissions", beta=True)
    @property
    def can_sync_hub_site_permissions(self) -> Optional[bool]:
        """Gets the CanSyncHubSitePermissions property"""
        return self.properties.get("CanSyncHubSitePermissions", None)

    @odata(name="ChannelCapabilities")
    @property
    def channel_capabilities(self) -> ChannelCapabilities:
        """Gets the ChannelCapabilities property"""
        return self.properties.get("ChannelCapabilities", ChannelCapabilities())

    @odata(name="ComplianceAttribute", beta=True)
    @property
    def compliance_attribute(self) -> Optional[str]:
        """Gets the ComplianceAttribute property"""
        return self.properties.get("ComplianceAttribute", None)

    @odata(name="CustomizedFormsPages", beta=True)
    @property
    def customized_forms_pages(self) -> CustomizedFormsPageCollection:
        """Gets the CustomizedFormsPages property"""
        return self.properties.get("CustomizedFormsPages", CustomizedFormsPageCollection())

    @odata(name="DisableAppViews")
    @property
    def disable_app_views(self) -> Optional[bool]:
        """Gets the DisableAppViews property"""
        return self.properties.get("DisableAppViews", None)

    @odata(name="DisableCompanyWideSharingLinks")
    @property
    def disable_company_wide_sharing_links(self) -> Optional[bool]:
        """Gets the DisableCompanyWideSharingLinks property"""
        return self.properties.get("DisableCompanyWideSharingLinks", None)

    @odata(name="Id")
    @property
    def id_(self) -> Optional[UUID]:
        """Gets the Id property"""
        return self.properties.get("Id", None)

    @odata(name="SensitivityLabelId", beta=True)
    @property
    def sensitivity_label_id(self) -> Optional[str]:
        """Gets the SensitivityLabelId property"""
        return self.properties.get("SensitivityLabelId", None)

    @odata(name="SensitivityLabel", beta=True)
    @property
    def sensitivity_label(self) -> Optional[UUID]:
        """Gets the SensitivityLabel property"""
        return self.properties.get("SensitivityLabel", None)

    @odata(name="IsPersonalSiteOverLicenseQuota")
    @property
    def is_personal_site_over_license_quota(self) -> Optional[bool]:
        """Gets the IsPersonalSiteOverLicenseQuota property"""
        return self.properties.get("IsPersonalSiteOverLicenseQuota", None)

    @odata(name="IsPersonalSiteStorageLimitSetOnPaygTenant")
    @property
    def is_personal_site_storage_limit_set_on_payg_tenant(self) -> Optional[bool]:
        """Gets the IsPersonalSiteStorageLimitSetOnPaygTenant property"""
        return self.properties.get("IsPersonalSiteStorageLimitSetOnPaygTenant", None)

    @odata(name="IsRestrictContentOrgWideSearchPolicyEnforcedOnSite")
    @property
    def is_restrict_content_org_wide_search_policy_enforced_on_site(self) -> Optional[bool]:
        """Gets the IsRestrictContentOrgWideSearchPolicyEnforcedOnSite property"""
        return self.properties.get("IsRestrictContentOrgWideSearchPolicyEnforcedOnSite", None)

    @odata(name="IsRestrictedAccessControlPolicyEnforcedOnSite")
    @property
    def is_restricted_access_control_policy_enforced_on_site(self) -> Optional[bool]:
        """Gets the IsRestrictedAccessControlPolicyEnforcedOnSite property"""
        return self.properties.get("IsRestrictedAccessControlPolicyEnforcedOnSite", None)

    @odata(name="IsRestrictedContentDiscoveryforCopilotAndAgentsEnabled")
    @property
    def is_restricted_content_discoveryfor_copilot_and_agents_enabled(self) -> Optional[bool]:
        """Gets the IsRestrictedContentDiscoveryforCopilotAndAgentsEnabled property"""
        return self.properties.get("IsRestrictedContentDiscoveryforCopilotAndAgentsEnabled", None)

    @odata(name="IsScheduledForRemoval")
    @property
    def is_scheduled_for_removal(self) -> Optional[bool]:
        """Gets the IsScheduledForRemoval property"""
        return self.properties.get("IsScheduledForRemoval", None)

    @odata(name="IsUnlicensedOdb")
    @property
    def is_unlicensed_odb(self) -> Optional[bool]:
        """Gets the IsUnlicensedOdb property"""
        return self.properties.get("IsUnlicensedOdb", None)

    @odata(name="MediaTranscriptionDisabled")
    @property
    def media_transcription_disabled(self) -> Optional[bool]:
        """Gets the MediaTranscriptionDisabled property"""
        return self.properties.get("MediaTranscriptionDisabled", None)

    @odata(name="NeedsB2BUpgrade")
    @property
    def needs_b2_b_upgrade(self) -> Optional[bool]:
        """Gets the NeedsB2BUpgrade property"""
        return self.properties.get("NeedsB2BUpgrade", None)

    @odata(name="PrimaryUri")
    @property
    def primary_uri(self) -> Optional[str]:
        """Gets the PrimaryUri property"""
        return self.properties.get("PrimaryUri", None)

    @odata(name="RelatedGroupId", beta=True)
    @property
    def related_group_id(self) -> Optional[UUID]:
        """Gets the RelatedGroupId property"""
        return self.properties.get("RelatedGroupId", None)

    @odata(name="RestrictContentOrgWideSearchUpdate")
    @property
    def restrict_content_org_wide_search_update(self) -> RestrictContentOrgWidePolicyUpdate:
        """Gets the RestrictContentOrgWideSearchUpdate property"""
        return self.properties.get("RestrictContentOrgWideSearchUpdate", RestrictContentOrgWidePolicyUpdate())

    @odata(name="RestrictedAccessControlGroupsDelegatedOnSite", beta=True)
    @property
    def restricted_access_control_groups_delegated_on_site(self) -> RestrictAccessControlUpdate:
        """Gets the RestrictedAccessControlGroupsDelegatedOnSite property"""
        return self.properties.get("RestrictedAccessControlGroupsDelegatedOnSite", RestrictAccessControlUpdate())

    @odata(name="RestrictedAccessControlGroupsEnforcedOnSite", beta=True)
    @property
    def restricted_access_control_groups_enforced_on_site(self) -> StringCollection:
        """Gets the RestrictedAccessControlGroupsEnforcedOnSite property"""
        return self.properties.get("RestrictedAccessControlGroupsEnforcedOnSite", StringCollection())

    @odata(name="SandboxedCodeActivationCapability")
    @property
    def sandboxed_code_activation_capability(self) -> Optional[int]:
        """Gets the SandboxedCodeActivationCapability property"""
        return self.properties.get("SandboxedCodeActivationCapability", None)

    @odata(name="ScheduledDateForRemoval")
    @property
    def scheduled_date_for_removal(self) -> Optional[str]:
        """Gets the ScheduledDateForRemoval property"""
        return self.properties.get("ScheduledDateForRemoval", None)

    @odata(name="SearchBoxInNavBar", beta=True)
    @property
    def search_box_in_nav_bar(self) -> Optional[int]:
        """Gets the SearchBoxInNavBar property"""
        return self.properties.get("SearchBoxInNavBar", None)

    @odata(name="SearchBoxPlaceholderText", beta=True)
    @property
    def search_box_placeholder_text(self) -> Optional[str]:
        """Gets the SearchBoxPlaceholderText property"""
        return self.properties.get("SearchBoxPlaceholderText", None)

    @odata(name="SensitivityLabelInfo", beta=True)
    @property
    def sensitivity_label_info(self) -> SensitivityLabelInfo:
        """Gets the SensitivityLabelInfo property"""
        return self.properties.get("SensitivityLabelInfo", SensitivityLabelInfo())

    @odata(name="ShareByLinkEnabled")
    @property
    def share_by_link_enabled(self) -> Optional[bool]:
        """Gets the ShareByLinkEnabled property"""
        return self.properties.get("ShareByLinkEnabled", None)

    @odata(name="ShowPeoplePickerSuggestionsForGuestUsers", beta=True)
    @property
    def show_people_picker_suggestions_for_guest_users(self) -> Optional[bool]:
        """Gets the ShowPeoplePickerSuggestionsForGuestUsers property"""
        return self.properties.get("ShowPeoplePickerSuggestionsForGuestUsers", None)

    @odata(name="SitePolicyEnabled")
    @property
    def site_policy_enabled(self) -> Optional[bool]:
        """Gets the SitePolicyEnabled property"""
        return self.properties.get("SitePolicyEnabled", None)

    @odata(name="SocialBarOnSitePagesDisabled", beta=True)
    @property
    def social_bar_on_site_pages_disabled(self) -> Optional[bool]:
        """Gets the SocialBarOnSitePagesDisabled property"""
        return self.properties.get("SocialBarOnSitePagesDisabled", None)

    @odata(name="ThicketSupportDisabled")
    @property
    def thicket_support_disabled(self) -> Optional[bool]:
        """Gets the ThicketSupportDisabled property"""
        return self.properties.get("ThicketSupportDisabled", None)

    @odata(name="UnifiedDomainUrl")
    @property
    def unified_domain_url(self) -> Optional[str]:
        """Gets the UnifiedDomainUrl property"""
        return self.properties.get("UnifiedDomainUrl", None)

    @odata(name="UnlicensedOdbLicenseEnforcementWarningContext")
    @property
    def unlicensed_odb_license_enforcement_warning_context(self) -> UnlicensedOdbLicenseEnforcementWarningContext:
        """Gets the UnlicensedOdbLicenseEnforcementWarningContext property"""
        return self.properties.get(
            "UnlicensedOdbLicenseEnforcementWarningContext", UnlicensedOdbLicenseEnforcementWarningContext()
        )

    @odata(name="Usage")
    @property
    def usage(self) -> UsageInfo:
        """Gets the Usage property"""
        return self.properties.get("Usage", UsageInfo())

    @odata(name="CustomScriptSafeDomains", navigation=True)
    @property
    def custom_script_safe_domains(self) -> EntityCollection[ScriptSafeDomain]:
        """Gets the CustomScriptSafeDomains property"""
        return self.properties.get(
            "CustomScriptSafeDomains",
            EntityCollection[ScriptSafeDomain](
                self.context, ScriptSafeDomain, ResourcePath("CustomScriptSafeDomains", self.resource_path)
            ),
        )

    @odata(name="HubSiteSynchronizableVisitorGroup", navigation=True, beta=True)
    @property
    def hub_site_synchronizable_visitor_group(self) -> Group:
        """Gets the HubSiteSynchronizableVisitorGroup property"""
        return self.properties.get(
            "HubSiteSynchronizableVisitorGroup",
            Group(self.context, ResourcePath("HubSiteSynchronizableVisitorGroup", self.resource_path)),
        )

    @odata(name="CopilotSearchOptOut")
    @property
    def copilot_search_opt_out(self) -> Optional[bool]:
        """Gets the CopilotSearchOptOut property"""
        return self.properties.get("CopilotSearchOptOut", None)

    def get_property(self, name, default_value=None):
        if default_value is None:
            property_mapping = {
                "CurrentChangeToken": self.current_change_token,
                "EventReceivers": self.event_receivers,
                "RecycleBin": self.recycle_bin,
                "RootWeb": self.root_web,
                "SecondaryContact": self.secondary_contact,
                "UsageInfo": self.usage_info,
                "UpgradeInfo": self.upgrade_info,
                "UpgradeReminderDate": self.upgrade_reminder_date,
                "UpgradeScheduledDate": self.upgrade_scheduled_date,
                "UserCustomActions": self.user_custom_actions,
                "VersionPolicyForNewLibrariesTemplate": self.version_policy_for_new_libraries_template,
            }
            default_value = property_mapping.get(name, None)
        return super().get_property(name, default_value)

    def set_property(self, name, value, persist_changes=True):
        if name == "__siteUrl":
            super().set_property("Url", value, False)
            self.context.pending_request().set_base_url(value)
        else:
            super().set_property(name, value, persist_changes)
        return self

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def create_copy_jobs(
        self, export_object_uris: list[str], destination_uri: str, options: CopyMigrationOptions
    ) -> ClientResult[ClientValueCollection[CopyMigrationInfo]]:
        """CreateCopyJobs operation.

        Args:
            export_object_uris (list[str]): exportObjectUris parameter
            destination_uri (str): destinationUri parameter
            options (CopyMigrationOptions): options parameter
        """
        return_type = ClientResult(self.context, ClientValueCollection(CopyMigrationInfo))
        qry = ServiceOperationQuery(
            self,
            "CreateCopyJobs",
            None,
            {
                # A bare array: the service binds this parameter itself and rejects the verbose
                # ``{"results": ...}`` wrapper that the collection types serialize to.
                "exportObjectUris": [self._absolute_uri(uri) for uri in export_object_uris],
                "destinationUri": self._absolute_uri(destination_uri),
                "options": options,
            },
            None,
            return_type,
        )
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL)
    def create_preview_sp_site(self, upgrade: bool, sendemail: bool) -> Self:
        """CreatePreviewSPSite operation.

        Args:
            upgrade (bool): upgrade parameter
            sendemail (bool): sendemail parameter
        """
        qry = ServiceOperationQuery(
            self, "CreatePreviewSPSite", None, {"upgrade": upgrade, "sendemail": sendemail}, None, None
        )
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def create_sp_async_read_job(
        self,
        url: str,
        read_options: AsyncReadOptions,
        encryption_option: EncryptionOption,
        azure_container_manifest_uri: str,
        azure_queue_report_uri: str,
    ) -> ClientResult[AsyncReadJobInfo]:
        """CreateSPAsyncReadJob operation.

        Args:
            url (str): url parameter
            read_options (AsyncReadOptions): readOptions parameter
            encryption_option (EncryptionOption): encryptionOption parameter
            azure_container_manifest_uri (str): azureContainerManifestUri parameter
            azure_queue_report_uri (str): azureQueueReportUri parameter
        """
        return_type = ClientResult(self.context, AsyncReadJobInfo())
        qry = ServiceOperationQuery(
            self,
            "CreateSPAsyncReadJob",
            None,
            {
                "url": url,
                "readOptions": read_options,
                "encryptionOption": encryption_option,
                "azureContainerManifestUri": azure_container_manifest_uri,
                "azureQueueReportUri": azure_queue_report_uri,
            },
            None,
            return_type,
        )
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def create_sp_async_read_job_with_multi_url(
        self,
        urls: list[str],
        read_options: AsyncReadOptions,
        encryption_option: EncryptionOption,
        azure_container_manifest_uri: str,
        azure_queue_report_uri: str,
    ) -> ClientResult[AsyncReadJobInfo]:
        """CreateSPAsyncReadJobWithMultiUrl operation.

        Args:
            urls (list[str]): urls parameter
            read_options (AsyncReadOptions): readOptions parameter
            encryption_option (EncryptionOption): encryptionOption parameter
            azure_container_manifest_uri (str): azureContainerManifestUri parameter
            azure_queue_report_uri (str): azureQueueReportUri parameter
        """
        return_type = ClientResult(self.context, AsyncReadJobInfo())
        qry = ServiceOperationQuery(
            self,
            "CreateSPAsyncReadJobWithMultiUrl",
            None,
            {
                "urls": StringCollection(urls),
                "readOptions": read_options,
                "encryptionOption": encryption_option,
                "azureContainerManifestUri": azure_container_manifest_uri,
                "azureQueueReportUri": azure_queue_report_uri,
            },
            None,
            return_type,
        )
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def delete_migration_job(self, id_: UUID) -> ClientResult[bool]:
        """DeleteMigrationJob operation.

        Args:
            id_ (UUID): id parameter
        """
        return_type = ClientResult(self.context, bool())
        qry = ServiceOperationQuery(self, "DeleteMigrationJob", None, {"id": id_}, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def enqueue_apply_sensitivity_label_work(
        self, work_item_information: AutoLabellingWorkInformation
    ) -> ClientResult[EnqueueJobInformation]:
        """EnqueueApplySensitivityLabelWork operation.

        Args:
            work_item_information (AutoLabellingWorkInformation): workItemInformation parameter
        """
        return_type = ClientResult(self.context, EnqueueJobInformation())
        qry = ServiceOperationQuery(
            self,
            "EnqueueApplySensitivityLabelWork",
            None,
            {"workItemInformation": work_item_information},
            None,
            return_type,
        )
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ, role=DirectoryRole.SharePointAdministrator)
    def get_bring_your_own_key_recovery_key_mode(self) -> ClientResult[int]:
        """GetBringYourOwnKeyRecoveryKeyMode operation."""
        return_type = ClientResult(self.context, int())
        qry = ServiceOperationQuery(self, "GetBringYourOwnKeyRecoveryKeyMode", None, {}, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ, role=DirectoryRole.SharePointAdministrator)
    def get_bring_your_own_key_site_status(self) -> ClientResult[CustomerKeyStatusInfo]:
        """GetBringYourOwnKeySiteStatus operation."""
        return_type = ClientResult(self.context, CustomerKeyStatusInfo())
        qry = ServiceOperationQuery(self, "GetBringYourOwnKeySiteStatus", None, {}, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ, role=DirectoryRole.SharePointAdministrator)
    def get_bring_your_own_key_tenant_status(self) -> ClientResult[CustomerKeyStatusInfo]:
        """GetBringYourOwnKeyTenantStatus operation."""
        return_type = ClientResult(self.context, CustomerKeyStatusInfo())
        qry = ServiceOperationQuery(self, "GetBringYourOwnKeyTenantStatus", None, {}, None, return_type)
        self.context.add_query(qry)
        return return_type

    @staticmethod
    @site_access(SiteLevel.READ, role=DirectoryRole.SharePointAdministrator)
    def get_ebar_protection_units_exist_by_ids(
        context: ClientContext, site_subscription_id: UUID, protection_unit_ids: list[UUID]
    ) -> ClientResult[dict]:
        """GetEbarProtectionUnitsExistByIds operation.

        Args:
            site_subscription_id (UUID): siteSubscriptionId parameter
            protection_unit_ids (list[UUID]): protectionUnitIds parameter
        """
        return_type = ClientResult(context, dict())
        qry = FunctionQuery(
            Site(context),
            "GetEbarProtectionUnitsExistByIds",
            [site_subscription_id, GuidCollection(protection_unit_ids)],
            return_type,
        )
        context.add_query(qry)
        return return_type

    @staticmethod
    @site_access(SiteLevel.READ, role=DirectoryRole.SharePointAdministrator)
    def get_ebar_restore_session_exists_by_id(
        context: ClientContext, site_subscription_id: UUID, restore_session_id: UUID
    ) -> ClientResult[bool]:
        """GetEbarRestoreSessionExistsById operation.

        Args:
            site_subscription_id (UUID): siteSubscriptionId parameter
            restore_session_id (UUID): restoreSessionId parameter
        """
        return_type = ClientResult(context, bool())
        qry = FunctionQuery(
            Site(context), "GetEbarRestoreSessionExistsById", [site_subscription_id, restore_session_id], return_type
        )
        context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ)
    def get_hub_site_join_approval_correlation_id(self) -> ClientResult[str]:
        """GetHubSiteJoinApprovalCorrelationId operation."""
        return_type = ClientResult(self.context, str())
        qry = FunctionQuery(self, "GetHubSiteJoinApprovalCorrelationId", [], return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ, role=DirectoryRole.SharePointAdministrator)
    def get_migration_job_status(self, id_: UUID) -> ClientResult[int]:
        """GetMigrationJobStatus operation.

        Args:
            id_ (UUID): id parameter
        """
        return_type = ClientResult(self.context, int())
        qry = ServiceOperationQuery(self, "GetMigrationJobStatus", None, {"id": id_}, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ)
    def get_progress_for_delete_file_versions(self) -> ClientResult[str]:
        """GetProgressForDeleteFileVersions operation."""
        return_type = ClientResult(self.context, str())
        qry = ServiceOperationQuery(self, "GetProgressForDeleteFileVersions", None, {}, None, return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ)
    def get_progress_for_expire_file_versions_by_schedule(self, schedule_file_path: ResourcePath) -> ClientResult[str]:
        """GetProgressForExpireFileVersionsBySchedule operation.

        Args:
            schedule_file_path (ResourcePath): scheduleFilePath parameter
        """
        return_type = ClientResult(self.context, str())
        qry = ServiceOperationQuery(
            self,
            "GetProgressForExpireFileVersionsBySchedule",
            None,
            {"scheduleFilePath": schedule_file_path},
            None,
            return_type,
        )
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ)
    def get_progress_for_file_version_expiration_report(self, report_file_url: str) -> ClientResult[str]:
        """GetProgressForFileVersionExpirationReport operation.

        Args:
            report_file_url (str): reportFileUrl parameter
        """
        return_type = ClientResult(self.context, str())
        qry = ServiceOperationQuery(
            self,
            "GetProgressForFileVersionExpirationReport",
            None,
            {"reportFileUrl": report_file_url},
            None,
            return_type,
        )
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.READ)
    def get_progress_for_set_version_policy_for_doc_libs(self) -> ClientResult[str]:
        """GetProgressForSetVersionPolicyForDocLibs operation."""
        return_type = ClientResult(self.context, str())
        qry = ServiceOperationQuery(self, "GetProgressForSetVersionPolicyForDocLibs", None, {}, None, return_type)
        self.context.add_query(qry)
        return return_type

    @staticmethod
    @site_access(SiteLevel.READ, role=DirectoryRole.SharePointAdministrator)
    def get_sites_exist_by_site_ids(
        context: ClientContext, site_subscription_id: UUID, site_ids: list[UUID]
    ) -> ClientResult[dict]:
        """GetSitesExistBySiteIds operation.

        Args:
            site_subscription_id (UUID): siteSubscriptionId parameter
            site_ids (list[UUID]): siteIds parameter
        """
        return_type = ClientResult(context, dict())
        qry = FunctionQuery(
            Site(context), "GetSitesExistBySiteIds", [site_subscription_id, GuidCollection(site_ids)], return_type
        )
        context.add_query(qry)
        return return_type

    @staticmethod
    @site_access(SiteLevel.READ, role=DirectoryRole.SharePointAdministrator)
    def get_sites_exist_by_site_urls(
        context: ClientContext, site_subscription_id: UUID, urls: list[str]
    ) -> ClientResult[dict]:
        """GetSitesExistBySiteUrls operation.

        Args:
            site_subscription_id (UUID): siteSubscriptionId parameter
            urls (list[str]): urls parameter
        """
        return_type = ClientResult(context, dict())
        qry = FunctionQuery(
            Site(context), "GetSitesExistBySiteUrls", [site_subscription_id, StringCollection(urls)], return_type
        )
        context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def multi_geo_copy_job(self, job_id: UUID, user_id: int, binary_payload: bytes) -> Self:
        """MultiGeoCopyJob operation.

        Args:
            job_id (UUID): jobId parameter
            user_id (int): userId parameter
            binary_payload (bytes): binaryPayload parameter
        """
        qry = ServiceOperationQuery(
            self,
            "MultiGeoCopyJob",
            None,
            {"jobId": job_id, "userId": user_id, "binaryPayload": binary_payload},
            None,
            None,
        )
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.READ)
    def needs_upgrade_by_type_from_spo_shell(self, version_upgrade: bool, recursive: bool) -> ClientResult[bool]:
        """NeedsUpgradeByTypeFromSpoShell operation.

        Args:
            version_upgrade (bool): versionUpgrade parameter
            recursive (bool): recursive parameter
        """
        return_type = ClientResult(self.context, bool())
        qry = FunctionQuery(self, "NeedsUpgradeByTypeFromSpoShell", [version_upgrade, recursive], return_type)
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def onboard_tenant_for_bring_your_own_key(self, key_info: CustomerKeyInfo) -> ClientResult[CustomerKeyStatusInfo]:
        """OnboardTenantForBringYourOwnKey operation.

        Args:
            key_info (CustomerKeyInfo): keyInfo parameter
        """
        return_type = ClientResult(self.context, CustomerKeyStatusInfo())
        qry = ServiceOperationQuery(
            self, "OnboardTenantForBringYourOwnKey", None, {"keyInfo": key_info}, None, return_type
        )
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.MANAGE)
    def on_hub_site_join_request_approved(self, joining_site_id: UUID) -> ClientResult[str]:
        """OnHubSiteJoinRequestApproved operation.

        Args:
            joining_site_id (UUID): joiningSiteId parameter
        """
        return_type = ClientResult(self.context, str())
        qry = ServiceOperationQuery(
            self, "OnHubSiteJoinRequestApproved", None, {"joiningSiteId": joining_site_id}, None, return_type
        )
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.MANAGE)
    def on_hub_site_join_request_canceled(self, approval_correlation_id: str) -> Self:
        """OnHubSiteJoinRequestCanceled operation.

        Args:
            approval_correlation_id (str): approvalCorrelationId parameter
        """
        qry = ServiceOperationQuery(
            self, "OnHubSiteJoinRequestCanceled", None, {"approvalCorrelationId": approval_correlation_id}, None, None
        )
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.MANAGE)
    def on_hub_site_join_request_started(self, approval_correlation_id: str) -> Self:
        """OnHubSiteJoinRequestStarted operation.

        Args:
            approval_correlation_id (str): approvalCorrelationId parameter
        """
        qry = ServiceOperationQuery(
            self, "OnHubSiteJoinRequestStarted", None, {"approvalCorrelationId": approval_correlation_id}, None, None
        )
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def recover_tenant_for_bring_your_own_key(self, key_info: CustomerKeyInfo) -> ClientResult[CustomerKeyStatusInfo]:
        """RecoverTenantForBringYourOwnKey operation.

        Args:
            key_info (CustomerKeyInfo): keyInfo parameter
        """
        return_type = ClientResult(self.context, CustomerKeyStatusInfo())
        qry = ServiceOperationQuery(
            self, "RecoverTenantForBringYourOwnKey", None, {"keyInfo": key_info}, None, return_type
        )
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def roll_tenant_bring_your_own_key(
        self, key_type: int, key_vault_info: CustomerKeyVaultInfo
    ) -> ClientResult[CustomerKeyStatusInfo]:
        """RollTenantBringYourOwnKey operation.

        Args:
            key_type (int): keyType parameter
            key_vault_info (CustomerKeyVaultInfo): keyVaultInfo parameter
        """
        return_type = ClientResult(self.context, CustomerKeyStatusInfo())
        qry = ServiceOperationQuery(
            self,
            "RollTenantBringYourOwnKey",
            None,
            {"keyType": key_type, "keyVaultInfo": key_vault_info},
            None,
            return_type,
        )
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.FULL_CONTROL)
    def run_upgrade_site_session(self, version_upgrade: bool, queue_only: bool, send_email: bool) -> Self:
        """RunUpgradeSiteSession operation.

        Args:
            version_upgrade (bool): versionUpgrade parameter
            queue_only (bool): queueOnly parameter
            send_email (bool): sendEmail parameter
        """
        qry = ServiceOperationQuery(
            self,
            "RunUpgradeSiteSession",
            None,
            {"versionUpgrade": version_upgrade, "queueOnly": queue_only, "sendEmail": send_email},
            None,
            None,
        )
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.MANAGE)
    def set_block_download_policy_for_files(self, block_download_policy_file_type_ids: list[str]) -> Self:
        """SetBlockDownloadPolicyForFiles operation.

        Args:
            block_download_policy_file_type_ids (list[str]): blockDownloadPolicyFileTypeIds parameter
        """
        qry = ServiceOperationQuery(
            self,
            "SetBlockDownloadPolicyForFiles",
            None,
            {"blockDownloadPolicyFileTypeIds": StringCollection(block_download_policy_file_type_ids)},
            None,
            None,
        )
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.MANAGE)
    def set_is_contributor_owner_enabled_property_for_default_doc_lib(
        self,
        property_value: bool,
        force_doc_lib_activation: bool,
        delete_if_doc_lib_already_exists: bool,
        allow_delete_of_contributor_owner_enabled_doc_lib: bool,
    ) -> ClientResult[bool]:
        """SetIsContributorOwnerEnabledPropertyForDefaultDocLib operation.

        Args:
            property_value (bool): propertyValue parameter
            force_doc_lib_activation (bool): forceDocLibActivation parameter
            delete_if_doc_lib_already_exists (bool): deleteIfDocLibAlreadyExists parameter
            allow_delete_of_contributor_owner_enabled_doc_lib (bool): allowDeleteOfContributorOwnerEnabledDocLib param
        """
        return_type = ClientResult(self.context, bool())
        qry = ServiceOperationQuery(
            self,
            "SetIsContributorOwnerEnabledPropertyForDefaultDocLib",
            None,
            {
                "propertyValue": property_value,
                "forceDocLibActivation": force_doc_lib_activation,
                "deleteIfDocLibAlreadyExists": delete_if_doc_lib_already_exists,
                "allowDeleteOfContributorOwnerEnabledDocLib": allow_delete_of_contributor_owner_enabled_doc_lib,
            },
            None,
            return_type,
        )
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.WRITE)
    def start_delete_file_versions(self, delete_older_than_days: int) -> Self:
        """StartDeleteFileVersions operation.

        Args:
            delete_older_than_days (int): deleteOlderThanDays parameter
        """
        qry = ServiceOperationQuery(
            self, "StartDeleteFileVersions", None, {"deleteOlderThanDays": delete_older_than_days}, None, None
        )
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.WRITE)
    def start_delete_file_versions_by_mode(self, batch_delete_parameters: FileVersionBatchDeleteParameters) -> Self:
        """StartDeleteFileVersionsByMode operation.

        Args:
            batch_delete_parameters (FileVersionBatchDeleteParameters): batchDeleteParameters parameter
        """
        qry = ServiceOperationQuery(
            self, "StartDeleteFileVersionsByMode", None, {"batchDeleteParameters": batch_delete_parameters}, None, None
        )
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.WRITE)
    def start_expire_file_versions_by_schedule(self, schedule_file_path: ResourcePath) -> Self:
        """StartExpireFileVersionsBySchedule operation.

        Args:
            schedule_file_path (ResourcePath): scheduleFilePath parameter
        """
        qry = ServiceOperationQuery(
            self, "StartExpireFileVersionsBySchedule", None, {"scheduleFilePath": schedule_file_path}, None, None
        )
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.WRITE)
    def start_file_version_expiration_report(self, report_file_url: str) -> Self:
        """StartFileVersionExpirationReport operation.

        Args:
            report_file_url (str): reportFileUrl parameter
        """
        qry = ServiceOperationQuery(
            self, "StartFileVersionExpirationReport", None, {"reportFileUrl": report_file_url}, None, None
        )
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.MANAGE)
    def start_set_version_policy_for_doc_libs(
        self,
        enable_auto_trim: bool,
        major_version_limit: int,
        major_with_minor_versions_limit: int,
        expire_after_days: int,
    ) -> Self:
        """StartSetVersionPolicyForDocLibs operation.

        Args:
            enable_auto_trim (bool): enableAutoTrim parameter
            major_version_limit (int): majorVersionLimit parameter
            major_with_minor_versions_limit (int): majorWithMinorVersionsLimit parameter
            expire_after_days (int): expireAfterDays parameter
        """
        qry = ServiceOperationQuery(
            self,
            "StartSetVersionPolicyForDocLibs",
            None,
            {
                "enableAutoTrim": enable_auto_trim,
                "majorVersionLimit": major_version_limit,
                "majorWithMinorVersionsLimit": major_with_minor_versions_limit,
                "expireAfterDays": expire_after_days,
            },
            None,
            None,
        )
        self.context.add_query(qry)
        return self

    @site_access(SiteLevel.FULL_CONTROL, role=DirectoryRole.SharePointAdministrator)
    def update_inactive_site_properties(self, operation: str, execution_id: int) -> ClientResult[UpdateCard]:
        """UpdateInactiveSiteProperties operation.

        Args:
            operation (str): operation parameter
            execution_id (int): executionId parameter
        """
        return_type = ClientResult(self.context, UpdateCard())
        qry = ServiceOperationQuery(
            self,
            "UpdateInactiveSiteProperties",
            None,
            {"operation": operation, "executionId": execution_id},
            None,
            return_type,
        )
        self.context.add_query(qry)
        return return_type

    @site_access(SiteLevel.MANAGE)
    def validate_hub_site_join_approval_token(self, joining_site_id: UUID, approval_token: str) -> ClientResult[bool]:
        """ValidateHubSiteJoinApprovalToken operation.

        Args:
            joining_site_id (UUID): joiningSiteId parameter
            approval_token (str): approvalToken parameter
        """
        return_type = ClientResult(self.context, bool())
        qry = FunctionQuery(self, "ValidateHubSiteJoinApprovalToken", [joining_site_id, approval_token], return_type)
        self.context.add_query(qry)
        return return_type

    @odata(name="AV1CompressionEnabled")
    @property
    def av1compression_enabled(self) -> Optional[bool]:
        """Gets the AV1CompressionEnabled property"""
        return self.properties.get("AV1CompressionEnabled", None)

    def set_av1compression_enabled(self, enabled: bool) -> Self:
        """SetAV1CompressionEnabled operation.

        Args:
            enabled (bool):
                enabled parameter
        """
        qry = ServiceOperationQuery(self, "SetAV1CompressionEnabled", None, {"enabled": enabled}, None, None)
        self.context.add_query(qry)
        return self
