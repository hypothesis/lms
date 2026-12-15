"""Service for authenticating with and making calls to the Panopto API.

Every Panopto instance serves its own copy of these, so swap in the host of
the install you are working with. The demo instance serves them without
credentials, which is enough to read them:

    API reference (Swagger UI)
        https://demo.hosted.panopto.com/Panopto/api/docs/index.html
        The endpoints and models this service uses are `/folders/{id}/children`,
        `/folders/{id}/sessions`, `/sessions/{id}` and `SessionUrls`.

    OAuth2 metadata
        https://demo.hosted.panopto.com/Panopto/oauth2/.well-known/openid-configuration
        Where the token and authorization endpoints and the supported grants
        come from, `client_credentials` among them.

    Embed API
        https://support.panopto.com/s/article/Learn-About-Panopto-Embed-API
        The postMessage protocol that Via's PanoptoVideoPlayer re-implements.
        Its script, which is the protocol's only real specification, is at
        https://developers.panopto.com/scripts/embedapi.min.js
"""

import logging
from collections.abc import Mapping
from urllib.parse import urlencode, urlparse, urlunparse

from marshmallow import EXCLUDE, Schema, fields, post_load

from lms.models import ApplicationInstance
from lms.models.oauth2_token import Service
from lms.services.aes import AESService
from lms.services.exceptions import ExternalRequestError, OAuth2TokenError
from lms.services.http import HTTPService
from lms.services.oauth_http import factory as oauth_http_factory
from lms.services.video._provider import VideoFile, VideoPlayback
from lms.validation._base import RequestsResponseSchema
from lms.validation.authentication import OAuthTokenResponseSchema

LOG = logging.getLogger(__name__)

ROOT_FOLDER_ID = "00000000-0000-0000-0000-000000000000"
"""Folder id that `/folders/{id}/children` treats as "the top level"."""

MAX_PAGES = 20
"""Cap on pages fetched per listing.

Panopto's list responses carry no total or page count, so we page until one
comes back empty.
"""


class _FolderSchema(Schema):
    class Meta:
        unknown = EXCLUDE

    id = fields.Str(required=True, data_key="Id")
    name = fields.Str(required=True, allow_none=True, data_key="Name")


class _SessionUrlsSchema(Schema):
    class Meta:
        unknown = EXCLUDE

    embed_url = fields.Str(data_key="EmbedUrl", allow_none=True)
    caption_download_url = fields.Str(data_key="CaptionDownloadUrl", allow_none=True)
    thumbnail_url = fields.Str(data_key="ThumbnailUrl", allow_none=True)


class _SessionSchema(Schema):
    class Meta:
        unknown = EXCLUDE

    id = fields.Str(required=True, data_key="Id")
    name = fields.Str(allow_none=True, data_key="Name")
    duration = fields.Float(allow_none=True, data_key="Duration")
    start_time = fields.Str(allow_none=True, data_key="StartTime")
    urls = fields.Nested(_SessionUrlsSchema, data_key="Urls")


class PanoptoFoldersSchema(RequestsResponseSchema):
    """Schema for Panopto `ListResponseOfFolder` responses."""

    results = fields.List(
        fields.Nested(_FolderSchema), required=True, data_key="Results"
    )

    @post_load
    def post_load(self, data, **_kwargs):
        return data["results"]


class PanoptoSessionsSchema(RequestsResponseSchema):
    """Schema for Panopto `ListResponseOfSession` responses."""

    results = fields.List(
        fields.Nested(_SessionSchema), required=True, data_key="Results"
    )

    @post_load
    def post_load(self, data, **_kwargs):
        return data["results"]


class PanoptoSessionSchema(RequestsResponseSchema):
    """Schema for Panopto `/sessions/{id}` responses."""

    id = fields.Str(required=True, data_key="Id")
    name = fields.Str(allow_none=True, data_key="Name")
    duration = fields.Float(allow_none=True, data_key="Duration")
    urls = fields.Nested(_SessionUrlsSchema, data_key="Urls")


class PanoptoService:
    """Panopto as a video provider. See `lms.services.video.VideoProvider`."""

    scheme = "panopto"

    def __init__(
        self,
        request,
        application_instance: ApplicationInstance,
        http_service: HTTPService,
        aes_service: AESService,
    ):
        settings = application_instance.settings
        self._host = settings.get("panopto", "host")
        self._client_id = settings.get("panopto", "client_id")
        self._client_secret = settings.get_secret(
            aes_service, "panopto", "client_secret"
        )
        self._request = request
        self._http_service = http_service
        self._service_access_token: str | None = None

    @staticmethod
    def enabled_for(application_instance: ApplicationInstance) -> bool:
        """Return whether Panopto is configured for this install."""
        settings = application_instance.settings
        return bool(
            settings.get("panopto", "host") and settings.get("panopto", "client_id")
        )

    def authorization_url(self, state: str) -> str:
        """Return the URL to send an instructor to, to authorize us."""
        return urlunparse(
            (
                "https",
                self._host,
                "Panopto/oauth2/connect/authorize",
                "",
                urlencode(
                    {
                        "client_id": self._client_id,
                        "response_type": "code",
                        "redirect_uri": self.redirect_uri(),
                        # `offline_access` is what gets us a refresh token.
                        "scope": "api offline_access",
                        "state": state,
                    }
                ),
                "",
            )
        )

    def redirect_uri(self) -> str:
        return self._request.route_url("panopto_api.oauth.callback")

    def get_access_token(self, code: str) -> None:
        """Fetch and persist an access token for the current user."""
        self._oauth_http.get_access_token(
            self._token_url(),
            self.redirect_uri(),
            auth=(self._client_id, self._client_secret),
            authorization_code=code,
        )

    def refresh_access_token(self) -> None:
        """Refresh the current user's access token."""
        self._oauth_http.refresh_access_token(
            self._token_url(),
            self.redirect_uri(),
            auth=(self._client_id, self._client_secret),
            prevent_concurrent_refreshes=True,
        )

    def list_media(self, folder_id: str | None = None) -> list[VideoFile]:
        """List the subfolders and videos of a folder in the user's library."""
        folder_id = folder_id or ROOT_FOLDER_ID

        folders: list[VideoFile] = [
            {
                "type": "Folder",
                "id": folder["id"],
                "display_name": folder["name"] or f"Folder {folder['id']}",
                "contents": {
                    "path": self._request.route_path(
                        "video_api.folders.media.list",
                        scheme=self.scheme,
                        folder_id=folder["id"],
                    )
                },
            }
            for folder in self._paginated(
                f"api/v1/folders/{folder_id}/children",
                PanoptoFoldersSchema,
                as_user=True,
            )
        ]
        folders.sort(key=lambda folder: folder["display_name"])

        videos: list[VideoFile] = []
        for session in self._paginated(
            f"api/v1/folders/{folder_id}/sessions", PanoptoSessionsSchema, as_user=True
        ):
            video: VideoFile = {
                "type": "File",
                "mime_type": "video",
                "id": f"{self.scheme}://media/{session['id']}",
                "display_name": session["name"] or f"Video {session['id']}",
            }
            if session.get("duration") is not None:
                video["duration"] = session["duration"]
            if session.get("start_time"):
                video["updated_at"] = session["start_time"]
            if thumbnail := (session.get("urls") or {}).get("thumbnail_url"):
                video["thumbnail_url"] = thumbnail
            videos.append(video)
        videos.sort(key=lambda video: video["display_name"])

        return folders + videos

    @classmethod
    def media_id_from_url(cls, url: str) -> str | None:
        """Extract the session id from a `panopto://media/{session_id}` URL."""
        parsed = urlparse(url)
        if parsed.scheme != cls.scheme or parsed.netloc != "media":
            return None
        return parsed.path[1:] or None

    def canonical_url(self, media_id: str) -> str:
        """Return the URL to save annotations on this video against.

        This is the viewer URL, which is also what the Panopto embed API's
        `getVideoUrl()` reports, and it doesn't change when the video is
        re-shared or a course is copied.
        """
        return f"https://{self._host}/Panopto/Pages/Viewer.aspx?id={media_id}"

    def playback(self, media_id: str) -> VideoPlayback | None:
        """Return the embed to play this video in, or None if there isn't one."""
        session = self._session(media_id)
        embed_url = (session.get("urls") or {}).get("embed_url")
        if not embed_url:
            return None

        return VideoPlayback(player="panopto", url=embed_url)

    def transcript_url(self, media_id: str) -> str | None:
        """Return Panopto's caption download URL, or None if there is none."""
        session = self._session(media_id)
        return (session.get("urls") or {}).get("caption_download_url") or None

    def fetch_transcript(self, media_id: str) -> str | None:
        """Return the video's captions as SRT, which Via can parse as-is."""
        if not (url := self.transcript_url(media_id)):
            return None

        response = self._http_service.get(url, headers=self._service_auth_header())
        return response.text

    def _session(self, media_id: str) -> dict:
        return self._api_request(f"api/v1/sessions/{media_id}", PanoptoSessionSchema)

    def _paginated(
        self,
        path: str,
        schema_cls: type[RequestsResponseSchema],
        as_user: bool = False,  # noqa: FBT001, FBT002
    ) -> list:
        """Fetch every page of a Panopto listing."""
        collated: list = []

        for page_number in range(MAX_PAGES):
            page = self._api_request(
                path, schema_cls, params={"pageNumber": page_number}, as_user=as_user
            )
            if not page:
                break
            collated += page

        return collated

    def _api_request(
        self,
        path: str,
        schema_cls: type[RequestsResponseSchema],
        params: Mapping[str, str | int] | None = None,
        as_user: bool = False,  # noqa: FBT001, FBT002
    ):
        """Make an API request and parse the JSON response.

        :param as_user:
            Make the request as the current LTI user rather than as the
            install. Only the file picker does this, so that an instructor
            sees their own library.
        """
        url = self._api_url(path, params)

        if not as_user:
            response = self._http_service.get(url, headers=self._service_auth_header())
            return schema_cls(response).parse()

        try:
            response = self._oauth_http.get(url)
        except ExternalRequestError as err:
            if getattr(err.response, "status_code", None) != 401:
                raise

            raise OAuth2TokenError(
                refreshable=True,
                refresh_route="panopto_api.oauth.refresh",
                refresh_service=Service.PANOPTO,
            ) from err

        return schema_cls(response).parse()

    def _api_url(self, path: str, params: Mapping[str, str | int] | None = None) -> str:
        url = f"https://{self._host}/Panopto/{path}"
        if params:
            url = f"{url}?{urlencode(params)}"
        return url

    def _token_url(self) -> str:
        return f"https://{self._host}/Panopto/oauth2/connect/token"

    def _service_auth_header(self) -> dict[str, str]:
        """Return an Authorization header for the install's own identity.

        The Panopto admin still has to grant that client access to the folders
        their instructors use, or these requests come back 403.

        The token is only cached for the life of this service (one request).
        """
        if not self._service_access_token:
            response = self._http_service.post(
                self._token_url(),
                data={"grant_type": "client_credentials", "scope": "api"},
                auth=(self._client_id, self._client_secret),
            )
            self._service_access_token = OAuthTokenResponseSchema(response).parse()[
                "access_token"
            ]

        return {"Authorization": f"Bearer {self._service_access_token}"}

    @property
    def _oauth_http(self):
        return oauth_http_factory({}, self._request, service=Service.PANOPTO)


def panopto_service_for(
    request, application_instance: ApplicationInstance
) -> PanoptoService:
    """Return a PanoptoService for an install, with no LTI user involved.

    Only the methods that read as the install work on the result: there is no
    user whose Panopto token `list_media` could use.
    """
    return PanoptoService(
        request,
        application_instance,
        http_service=request.find_service(name="http"),
        aes_service=request.find_service(AESService),
    )


def factory(_context, request) -> PanoptoService:
    return PanoptoService(
        request,
        request.lti_user.application_instance,
        http_service=request.find_service(name="http"),
        aes_service=request.find_service(AESService),
    )
