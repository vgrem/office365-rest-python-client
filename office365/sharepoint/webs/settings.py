"""The web-scope settings a copy carries, named once.

Replaying a list's structure reproduces its columns, content types and views — never the
web that hosts them, and the web is what a visitor actually sees. Two of its members are
plain writable strings over REST and carry the site's identity (page header, search
results, the site card), so a copy writes those and leaves the rest alone:

* ``Title``
* ``Description``

They are named here, not spelled at each call site, because the set is a fact of its own:
:attr:`Web.settings <office365.sharepoint.webs.web.Web.settings>` reports it, and
:func:`comparable` puts a read of it in the form two webs compare in.

What a copy deliberately does not carry is named rather than implied away: **branding**
(master page, theme, logo, alternate CSS) and **site-collection and regional settings**
(time zone, locale, quotas, sharing capability, hub association) are separate concerns with
their own rules — and REST exposes no working write path for most of the latter.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Dict, Tuple

__all__ = ["WEB_SETTINGS", "comparable"]

#: The members of ``SP.Web`` a copy carries, in the order a report names them.
WEB_SETTINGS: Tuple[str, ...] = ("Title", "Description")


def comparable(settings: Mapping[str, object]) -> Dict[str, str]:
    """These settings as two webs compare them: an unset member spelled as an empty string.

    Both members are strings the service never accepts a null for, while a web always
    *reports* a title and may omit an empty description — so "unset" is compared as ``""``,
    never as ``None``. Without that, a web whose description reads back absent would look
    different on every re-run and be written again forever.
    """
    return {name: "" if settings.get(name) is None else str(settings[name]) for name in WEB_SETTINGS if name in settings}
