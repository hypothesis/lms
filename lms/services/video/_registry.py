"""Lookup of the video provider that handles a given document URL.

Assignments store their video as `<scheme>://media/<id>`, so the scheme is
what picks the provider. Adding a provider means adding a row here; the launch
view, `document_uri` and the file picker don't change.
"""

from dataclasses import dataclass
from urllib.parse import urlparse

from lms.models import ApplicationInstance
from lms.services.video._provider import VideoProvider
from lms.services.video.kaltura import KalturaService, kaltura_service_for
from lms.services.video.panopto import PanoptoService, panopto_service_for


@dataclass(frozen=True)
class VideoProviderEntry:
    """A registered video provider."""

    iface: type
    """The service interface, for `request.find_service()`."""

    factory: object
    """`(request, application_instance) -> VideoProvider`.

    Used where the provider is needed for an application instance other than
    the current request's, which happens when Via fetches a transcript and
    there is no LTI user.
    """

    label: str
    """Name shown to instructors in the file picker."""


VIDEO_PROVIDERS: dict[str, VideoProviderEntry] = {
    PanoptoService.scheme: VideoProviderEntry(
        iface=PanoptoService, factory=panopto_service_for, label="Panopto"
    ),
    KalturaService.scheme: VideoProviderEntry(
        iface=KalturaService, factory=kaltura_service_for, label="Kaltura"
    ),
}


def video_provider_scheme(document_url: str) -> str | None:
    """Return the video provider scheme of `document_url`, or None.

    Canvas Studio and YouTube videos are *not* included: they predate this
    interface and are still handled by name. See `lms.services.video`.
    """
    scheme = urlparse(document_url).scheme
    return scheme if scheme in VIDEO_PROVIDERS else None


def video_provider_for(request, document_url: str) -> VideoProvider | None:
    """Return the provider that handles `document_url`, or None.

    The provider acts as the user making the request.
    """
    if not (scheme := video_provider_scheme(document_url)):
        return None

    return request.find_service(VIDEO_PROVIDERS[scheme].iface)


def video_provider_for_scheme(
    request, scheme: str, application_instance: ApplicationInstance
) -> VideoProvider | None:
    """Return the provider for `scheme`, configured for `application_instance`.

    Unlike `video_provider_for` this doesn't need an LTI user, so it works for
    requests that Via makes back to us.
    """
    if not (entry := VIDEO_PROVIDERS.get(scheme)):
        return None

    return entry.factory(request, application_instance)  # type: ignore[operator]
