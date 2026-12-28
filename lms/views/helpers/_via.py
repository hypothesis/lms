"""Via-related view helpers."""

from urllib.parse import urlencode, urlparse, urlunparse

from h_vialib import ViaClient
from h_vialib.secure import ViaSecureURL

__all__ = ["via_url"]


def _common_via_params(request) -> dict:
    return {
        "via.client.requestConfigFromFrame.origin": request.host_url,
        "via.client.requestConfigFromFrame.ancestorLevel": "2",
        # These parameters match defaults set in `h_vialib`. We reproduce them
        # here to get consistent configuration between `via_url`,
        # `via_video_url` etc.
        "via.client.ignoreOtherConfiguration": "1",
        "via.client.openSidebar": "1",
        "via.external_link_mode": "new-tab",
    }


def via_url(  # noqa: PLR0913
    request, document_url, content_type=None, options=None, headers=None, query=None
):
    """
    Return the Via URL for annotating the given ``document_url``.

    The location of Via is controlled with the VIA_URL environment variable.

    Return the URL to be used as the ``src`` attribute of the Via iframe in
    order to annotate the given ``document_url``.

    :param request: Request object
    :param document_url: Document URL to present in Via
    :param content_type: Either "pdf" or "html" if known, None if not
    :param options: Any extra options for the url
    :param headers: Headers for the request to `document_url`
    :param query: Query parameters for the request to `document_url`. Encrypted on transit.
    :return: A URL string
    """
    if not options:
        options = {}

    options.update(_common_via_params(request))

    return ViaClient(
        service_url=request.registry.settings["via_url"],
        secret=request.registry.settings["via_secret"],
    ).url_for(
        document_url,
        content_type,
        blocked_for="lms",
        options=options,
        headers=headers,
        query=query,
    )


def via_video_url(
    request,
    canonical_url: str,
    media_url: str,
    transcript_url: str | None = None,
    player: str | None = None,
) -> str:
    """
    Return the URL for annotating a video transcript through Via.

    :param request: Pyramid request
    :param canonical_url: URL to save with annotations
    :param media_url:
        URL the player loads. For the default player this is a URL a `<video>`
        element can display; other players define their own meaning for it.
    :param transcript_url:
        URL of the video's transcript, in SRT or WebVTT formats. None if the
        video has no transcript, in which case Via shows the video on its own.
    :param player:
        Name of the Via player component to use. None for Via's default.
    """

    params = {
        **_common_via_params(request),
        "allow_download": "0",  # Disable download controls in UI
        "url": canonical_url,
        "media_url": media_url,
    }
    if transcript_url:
        params["transcript"] = transcript_url
    if player:
        params["player"] = player

    via_service_url = urlparse(request.registry.settings["via_url"])
    unsigned_url = urlunparse(
        (
            via_service_url.scheme,
            via_service_url.netloc,
            "video",
            "",
            urlencode(params),
            "",
        )
    )

    secure_url = ViaSecureURL(request.registry.settings["via_secret"])
    return secure_url.create(unsigned_url)
