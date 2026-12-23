"""Service for authenticating with and making calls to the Kaltura API.

Unlike the other providers, Kaltura has no OAuth flow. `session.start` trades
the install's partner id and admin secret for a Kaltura Session ("KS").
That happens entirely server to server, so there is no popup, no callback 
route and no per-user token: an instructor never authorizes anything.

    API reference
        https://www.kaltura.com/api_v3/testmeDoc/
        The services this uses are `session`, `media`, `category` and
        `caption_captionasset`.

    Sessions and security
        https://developer.kaltura.com/api-docs/VPaaS-API-Getting-Started/Kaltura_API_Authentication_and_Security.html
"""

import logging
from typing import Any
from urllib.parse import urlparse

from lms.models import ApplicationInstance
from lms.services.aes import AESService
from lms.services.exceptions import ExternalRequestError
from lms.services.http import HTTPService
from lms.services.video._provider import VideoFile, VideoPlayback

LOG = logging.getLogger(__name__)

DEFAULT_SERVICE_URL = "https://www.kaltura.com"

ROOT_CATEGORY_ID = "0"
"""Parent id that `category.list` treats as "the top level"."""

PAGE_SIZE = 50
MAX_PAGES = 20
"""Cap on pages fetched per listing. See `_paginated`."""

SESSION_TYPE_ADMIN = 2
"""`KalturaSessionType.ADMIN`, which can read every entry in the account."""

PARSEABLE_CAPTION_FORMATS = ("1", "3")
"""`KalturaCaptionType` values for SRT and WEBVTT, in order of preference.

Kaltura also stores captions as DFXP, CAP and SCC, which Via's transcript
endpoint can't parse. A video whose only captions are in one of those is
treated as having none, and launches in no-transcript mode.
"""


class KalturaService:
    """Kaltura as a video provider. See `lms.services.video.VideoProvider`."""

    scheme = "kaltura"

    def __init__(
        self,
        request,
        application_instance: ApplicationInstance,
        http_service: HTTPService,
        aes_service: AESService,
    ):
        settings = application_instance.settings
        self._partner_id = settings.get("kaltura", "partner_id")
        self._admin_secret = settings.get_secret(aes_service, "kaltura", "admin_secret")
        self._service_url = (
            settings.get("kaltura", "service_url") or DEFAULT_SERVICE_URL
        ).rstrip("/")
        self._request = request
        self._http_service = http_service
        self._session_key: str | None = None

    @staticmethod
    def enabled_for(application_instance: ApplicationInstance) -> bool:
        """Return whether Kaltura is configured for this install."""
        return bool(application_instance.settings.get("kaltura", "partner_id"))

    def list_media(self, folder_id: str | None = None) -> list[VideoFile]:
        """List the subcategories and videos of a category."""
        folder_id = folder_id or ROOT_CATEGORY_ID

        folders: list[VideoFile] = [
            {
                "type": "Folder",
                "id": str(category["id"]),
                "display_name": category.get("name") or f"Category {category['id']}",
                "contents": {
                    "path": self._request.route_path(
                        "kaltura_api.categories.media.list",
                        category_id=category["id"],
                    )
                },
            }
            for category in self._paginated(
                "category", "list", {"filter[parentIdEqual]": folder_id}
            )
        ]
        folders.sort(key=lambda folder: folder["display_name"])

        entry_filter: dict[str, Any]
        if folder_id == ROOT_CATEGORY_ID:
            entry_filter = {"filter[categoriesIdsEmpty]": 1}
        else:
            entry_filter = {"filter[categoriesIdsMatchOr]": folder_id}

        videos: list[VideoFile] = []
        for entry in self._paginated("media", "list", entry_filter):
            video: VideoFile = {
                "type": "File",
                "mime_type": "video",
                "id": f"{self.scheme}://media/{entry['id']}",
                "display_name": entry.get("name") or f"Video {entry['id']}",
            }
            if entry.get("duration"):
                video["duration"] = float(entry["duration"])
            if entry.get("thumbnailUrl"):
                video["thumbnail_url"] = entry["thumbnailUrl"]
            videos.append(video)
        videos.sort(key=lambda video: video["display_name"])

        return folders + videos

    @classmethod
    def media_id_from_url(cls, url: str) -> str | None:
        """Extract the entry id from a `kaltura://media/{entry_id}` URL."""
        parsed = urlparse(url)
        if parsed.scheme != cls.scheme or parsed.netloc != "media":
            return None
        return parsed.path[1:] or None

    def canonical_url(self, media_id: str) -> str:
        """Return the URL to save annotations on this video against."""
        return f"{self._service_url}/api_v3/service/media/action/get/entryId/{media_id}"

    def playback(self, media_id: str) -> VideoPlayback | None:
        """Return the URL to play this video from, or None if there isn't one.

        Kaltura hands over a URL that a `<video>` element can load.
        """
        entry = self._api_request("media", "get", {"entryId": media_id})
        data_url = entry.get("dataUrl")
        if not data_url:
            return None

        return VideoPlayback(player="html-video", url=f"{data_url}/ks/{self._ks()}")

    def transcript_url(self, media_id: str) -> str | None:
        """Return the URL of a caption file Via can parse, or None."""
        caption = self._caption_asset(media_id)
        if not caption:
            return None

        return self._api_request(
            "caption_captionasset", "getUrl", {"id": caption["id"]}
        )

    def fetch_transcript(self, media_id: str) -> str | None:
        """Return the captions, in SRT or WebVTT, which Via parses as-is.

        Security: this reads the captions with the install's own credentials
        and does not check whether the current user should have access to the
        video. Only call it for a video the assignment being launched points
        at.
        """
        if not (url := self.transcript_url(media_id)):
            return None

        return self._http_service.get(url).text

    def _caption_asset(self, media_id: str) -> dict | None:
        """Return the caption asset to use for an entry, or None.

        Kaltura allows several caption assets per entry, in different
        languages and formats. Prefer the one the account marks as default,
        and ignore formats Via can't read.
        """
        assets = self._paginated(
            "caption_captionasset", "list", {"filter[entryIdEqual]": media_id}
        )
        usable = [
            asset
            for asset in assets
            if str(asset.get("format")) in PARSEABLE_CAPTION_FORMATS
        ]
        if not usable:
            return None

        return next((asset for asset in usable if asset.get("isDefault")), usable[0])

    def _ks(self) -> str:
        """Return a Kaltura Session for the install, creating one if needed.

        The session is only cached for the life of this service, which is one
        request.
        """
        session_key: str = self._session_key or self._call(
            "session",
            "start",
            {
                "secret": self._admin_secret,
                "partnerId": self._partner_id,
                "type": SESSION_TYPE_ADMIN,
                # Kaltura records this against the session. There is no
                # per-user authorization, so it only identifies us.
                "userId": "hypothesis",
            },
            with_session=False,
        )
        self._session_key = session_key

        return session_key

    def _paginated(self, service: str, action: str, params: dict) -> list[dict]:
        """Fetch every page of a Kaltura listing."""
        collated: list[dict] = []

        for page_index in range(1, MAX_PAGES + 1):
            response = self._api_request(
                service,
                action,
                {
                    **params,
                    "pager[pageSize]": PAGE_SIZE,
                    "pager[pageIndex]": page_index,
                },
            )
            objects = response.get("objects") or []
            collated += objects
            if len(objects) < PAGE_SIZE:
                break

        return collated

    def _api_request(self, service: str, action: str, params: dict) -> Any:
        """Make an API call carrying the install's session."""
        return self._call(service, action, params)

    def _call(
        self,
        service: str,
        action: str,
        params: dict,
        with_session: bool = True,  # noqa: FBT001, FBT002
    ) -> Any:
        """Post to a Kaltura service action and return the parsed response.

        Kaltura answers 200 even when the call failed, with an error object in
        the body, so the response has to be inspected rather than the status
        code.
        """
        data = {**params, "format": 1}  # `format=1` is Kaltura's JSON
        if with_session:
            data["ks"] = self._ks()

        response = self._http_service.post(
            f"{self._service_url}/api_v3/service/{service}/action/{action}",
            data=data,
        )
        parsed = response.json()

        if (
            isinstance(parsed, dict)
            and parsed.get("objectType") == "KalturaAPIException"
        ):
            raise ExternalRequestError(
                message=f"Kaltura API error: {parsed.get('code')}",
                response=response,
            )

        return parsed


def kaltura_service_for(
    request, application_instance: ApplicationInstance
) -> KalturaService:
    """Return a KalturaService for an install, with no LTI user involved."""
    return KalturaService(
        request,
        application_instance,
        http_service=request.find_service(name="http"),
        aes_service=request.find_service(AESService),
    )


def factory(_context, request) -> KalturaService:
    return KalturaService(
        request,
        request.lti_user.application_instance,
        http_service=request.find_service(name="http"),
        aes_service=request.find_service(AESService),
    )
