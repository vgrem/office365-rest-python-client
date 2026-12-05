"""An address to name a web by, when a note or a report has to point at one.

:attr:`~office365.sharepoint.webs.web.Web.absolute_url` answers ``None`` when a read
dropped both spellings of a web's URL, and deliberately: a web does not infer its
location from the context it was reached through, which may be bound to another site.
A report cannot take that position -- a note about a web with no address names nothing
-- and the run did reach a site, so that site's base URL is the address an operator can
act on.

:func:`web_url` is :attr:`Web.absolute_url <office365.sharepoint.webs.web.Web.absolute_url>`
and, when that answers nothing, the address the context was bound to -- which is why it
reads a web and a context in one line.

What it is *not* is a general answer to "where is this web?": ``_own_url`` in
:mod:`office365.migration.sharepoint.resolvers` is the same reader without the fallback,
because its three callers decide which site a context is rooted at, and a subsite that
fell back to the site it hangs from would make the child the parent. These callers write
notes, not structure, and each reaches its web through a context rooted at that web -- so
the fallback names the same web, and names something where ``None`` would name nothing.

One expression, because five modules ask the question: branding, web settings, site
verification, navigation rewriting and the resolver's failure messages all write a note
that has to say *which* web it is about.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from office365.sharepoint.webs.web import Web

__all__ = ["web_url"]


def web_url(web: "Web") -> str:
    """The web's own URL, or the base URL of the site its context is bound to."""
    return web.absolute_url or str(web.context.base_url or "")
