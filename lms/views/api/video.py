"""Provider-agnostic views for picking and launching video assignments.

These replace the per-provider views that Canvas Studio has. Which provider
handles a request is decided by a URL scheme, so adding a provider adds no
views here.
"""

from h_vialib.exceptions import TokenException
from h_vialib.secure import ViaSecureURL
from pyramid.httpexceptions import HTTPNotFound, HTTPUnauthorized
from pyramid.response import Response
from pyramid.view import view_config

from lms.security import Permissions
from lms.services.video import (
    VideoUnavailableError,
    video_provider_by_scheme,
    video_provider_for,
    video_provider_for_scheme,
)
from lms.views.helpers import via_video_url


@view_config(
    request_method="GET",
    route_name="video_api.via_url",
    renderer="json",
    permission=Permissions.API,
)
def via_url(request):
    """Return the Via URL for the video this assignment points at."""
    assignment = request.find_service(name="assignment").get_assignment(
        request.lti_user.application_instance.tool_consumer_instance_guid,
        request.lti_user.lti.assignment_id,
    )
    document_url = assignment.document_url

    provider = video_provider_for(request, document_url)
    media_id = provider.media_id_from_url(document_url) if provider else None
    if not provider or not media_id:
        raise HTTPNotFound("This assignment's video could not be found")  # noqa: EM101, TRY003

    # Resolve playback before the transcript: if the video can't be played
    # there is no point telling the user about a missing transcript, which
    # they could otherwise go and fix for nothing.
    playback = provider.playback(media_id)
    if not playback:
        raise VideoUnavailableError(
            provider.scheme, "Hypothesis was unable to load this video"
        )

    # A video with no transcript still launches: Via shows the video with
    # guidance to annotate it with Page Notes instead.
    transcript_url = (
        _transcript_url(request, provider.scheme, media_id)
        if provider.transcript_url(media_id)
        else None
    )

    return {
        "via_url": via_video_url(
            request,
            provider.canonical_url(media_id),
            playback.url,
            transcript_url,
            player=playback.player,
        )
    }


@view_config(
    request_method="GET",
    route_name="video_api.media.list",
    renderer="json",
    permission=Permissions.API,
)
@view_config(
    request_method="GET",
    route_name="video_api.folders.media.list",
    renderer="json",
    permission=Permissions.API,
)
def list_media(request):
    """List a provider's folders and videos for the file picker."""
    provider = video_provider_by_scheme(request, request.matchdict["scheme"])
    if not provider:
        raise HTTPNotFound()  # noqa: RSE102

    return provider.list_media(request.matchdict.get("folder_id"))


@view_config(request_method="GET", route_name="video_api.transcript")
def transcript(request):
    """Serve a video's transcript to Via.

    Providers serve transcripts from URLs that need their own credentials, in
    formats Via doesn't always parse, so we fetch and serve it ourselves
    rather than handing Via a URL it can't read.

    Via calls this with no LTI session, so the request authenticates itself
    with the signature we put on the URL at launch. Security: holding a valid
    signature is what grants access to the transcript, exactly as it does for
    the Via URL the same launch produced.
    """
    secure_url = ViaSecureURL(request.registry.settings["via_secret"])
    try:
        secure_url.verify(request.url)
    except TokenException as err:
        raise HTTPUnauthorized() from err  # noqa: RSE102

    application_instance = request.find_service(name="application_instance").get_by_id(
        int(request.params["application_instance_id"])
    )
    provider = video_provider_for_scheme(
        request, request.params["scheme"], application_instance
    )
    if not provider:
        raise HTTPNotFound()  # noqa: RSE102

    contents = provider.fetch_transcript(request.params["media_id"])
    if contents is None:
        raise HTTPNotFound()  # noqa: RSE102

    return Response(contents, content_type="text/plain", charset="utf-8")


def _transcript_url(request, scheme: str, media_id: str) -> str:
    """Return a signed URL that Via can fetch this transcript from."""
    url = request.route_url(
        "video_api.transcript",
        _query={
            "scheme": scheme,
            "media_id": media_id,
            "application_instance_id": request.lti_user.application_instance.id,
        },
    )

    return ViaSecureURL(request.registry.settings["via_secret"]).create(url)
