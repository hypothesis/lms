from unittest.mock import create_autospec, sentinel

import pytest
from h_matchers import Any

from lms.models.oauth2_token import Service
from lms.services.exceptions import ExternalRequestError, OAuth2TokenError
from lms.services.oauth_http import OAuthHTTPService
from lms.services.video import VideoPlayback
from lms.services.video.panopto import (
    MAX_PAGES,
    PanoptoService,
    factory,
    panopto_service_for,
)
from tests import factories

HOST = "hypothesis.hosted.panopto.com"
SESSION_ID = "11111111-2222-3333-4444-555555555555"
ROOT_FOLDER_ID = "00000000-0000-0000-0000-000000000000"


def api_response(body):
    return factories.requests.Response(status_code=200, json_data=body)


@pytest.mark.usefixtures("aes_service", "panopto_settings", "oauth_http_factory")
class TestPanoptoService:
    def test_enabled_for(self, pyramid_request):
        assert PanoptoService.enabled_for(pyramid_request.lti_user.application_instance)

    def test_enabled_for_unconfigured_install(self):
        application_instance = factories.ApplicationInstance()

        assert not PanoptoService.enabled_for(application_instance)

    def test_authorization_url(self, svc):
        url = svc.authorization_url("the_state")

        assert url == Any.url.matching(
            f"https://{HOST}/Panopto/oauth2/connect/authorize"
        ).with_query(
            {
                "client_id": "the_client_id",
                "response_type": "code",
                "redirect_uri": "http://example.com/api/panopto/oauth/callback",
                "scope": "api offline_access",
                "state": "the_state",
            }
        )

    def test_get_access_token(self, svc, oauth_http_service, client_secret):
        svc.get_access_token("the_code")

        oauth_http_service.get_access_token.assert_called_once_with(
            f"https://{HOST}/Panopto/oauth2/connect/token",
            "http://example.com/api/panopto/oauth/callback",
            auth=("the_client_id", client_secret),
            authorization_code="the_code",
        )

    def test_refresh_access_token(self, svc, oauth_http_service, client_secret):
        svc.refresh_access_token()

        oauth_http_service.refresh_access_token.assert_called_once_with(
            f"https://{HOST}/Panopto/oauth2/connect/token",
            "http://example.com/api/panopto/oauth/callback",
            auth=("the_client_id", client_secret),
            prevent_concurrent_refreshes=True,
        )

    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            (f"panopto://media/{SESSION_ID}", SESSION_ID),
            ("panopto://media/", None),
            ("canvas-studio://media/4", None),
            ("https://example.com/video", None),
        ],
    )
    def test_media_id_from_url(self, url, expected):
        assert PanoptoService.media_id_from_url(url) == expected

    def test_canonical_url(self, svc):
        assert (
            svc.canonical_url(SESSION_ID)
            == f"https://{HOST}/Panopto/Pages/Viewer.aspx?id={SESSION_ID}"
        )

    def test_list_media(self, svc, oauth_http_service):
        oauth_http_service.get.side_effect = self.listing_handler()

        files = svc.list_media()

        assert files == [
            {
                "type": "Folder",
                "id": "folder_1",
                "display_name": "A folder",
                "contents": {"path": "/api/video/panopto/folders/folder_1/media"},
            },
            {
                "type": "Folder",
                "id": "folder_2",
                "display_name": "Folder folder_2",
                "contents": {"path": "/api/video/panopto/folders/folder_2/media"},
            },
            {
                "type": "File",
                "mime_type": "video",
                "id": f"panopto://media/{SESSION_ID}",
                "display_name": "A video",
                "duration": 120.0,
                "updated_at": "2024-01-01T00:00:00Z",
                "thumbnail_url": "https://thumbnails.example.com/1",
            },
            {
                "type": "File",
                "mime_type": "video",
                "id": "panopto://media/session_2",
                "display_name": "Video session_2",
            },
        ]

    def test_list_media_lists_the_root_folder_by_default(self, svc, oauth_http_service):
        oauth_http_service.get.side_effect = self.listing_handler()

        svc.list_media()

        oauth_http_service.get.assert_any_call(
            f"https://{HOST}/Panopto/api/v1/folders/{ROOT_FOLDER_ID}/children?pageNumber=0"
        )

    def test_list_media_of_a_folder(self, svc, oauth_http_service):
        oauth_http_service.get.side_effect = self.listing_handler()

        svc.list_media("folder_1")

        oauth_http_service.get.assert_any_call(
            f"https://{HOST}/Panopto/api/v1/folders/folder_1/sessions?pageNumber=0"
        )

    def test_list_media_pages_until_a_page_is_empty(self, svc, oauth_http_service):
        pages = {
            0: {"Results": [{"Id": "folder_1", "Name": "A folder"}]},
            1: {"Results": [{"Id": "folder_2", "Name": "Another folder"}]},
        }

        def handler(url, **_kwargs):
            page = int(url.rsplit("=", 1)[1])
            if "children" not in url:
                return api_response({"Results": []})
            return api_response(pages.get(page, {"Results": []}))

        oauth_http_service.get.side_effect = handler

        files = svc.list_media()

        assert [file["id"] for file in files] == ["folder_1", "folder_2"]

    def test_list_media_stops_paging_at_the_cap(self, svc, oauth_http_service):
        def handler(url, **_kwargs):
            if "children" not in url:
                return api_response({"Results": []})
            page = int(url.rsplit("=", 1)[1])
            return api_response({"Results": [{"Id": f"folder_{page}", "Name": "f"}]})

        oauth_http_service.get.side_effect = handler

        files = svc.list_media()

        assert len(files) == MAX_PAGES

    def test_list_media_raises_OAuth2TokenError_when_unauthorized(
        self, svc, oauth_http_service
    ):
        oauth_http_service.get.side_effect = ExternalRequestError(
            response=factories.requests.Response(status_code=401)
        )

        with pytest.raises(OAuth2TokenError) as exc_info:
            svc.list_media()

        assert exc_info.value.refresh_route == "panopto_api.oauth.refresh"
        assert exc_info.value.refresh_service == Service.PANOPTO

    def test_list_media_reraises_other_errors(self, svc, oauth_http_service):
        oauth_http_service.get.side_effect = ExternalRequestError(
            response=factories.requests.Response(status_code=403)
        )

        with pytest.raises(ExternalRequestError):
            svc.list_media()

    def test_playback(self, svc, http_service):
        http_service.get.return_value = api_response(
            {
                "Id": SESSION_ID,
                "Name": "A video",
                "Urls": {"EmbedUrl": f"https://{HOST}/Panopto/Pages/Embed.aspx?id=x"},
            }
        )

        playback = svc.playback(SESSION_ID)

        assert playback == VideoPlayback(
            player="panopto", url=f"https://{HOST}/Panopto/Pages/Embed.aspx?id=x"
        )

    def test_playback_reads_as_the_install(self, svc, http_service):
        http_service.get.return_value = api_response(
            {"Id": SESSION_ID, "Urls": {"EmbedUrl": "https://embed.example.com"}}
        )

        svc.playback(SESSION_ID)

        http_service.get.assert_called_once_with(
            f"https://{HOST}/Panopto/api/v1/sessions/{SESSION_ID}",
            headers={"Authorization": "Bearer the_service_token"},
        )

    def test_playback_when_there_is_no_embed(self, svc, http_service):
        http_service.get.return_value = api_response({"Id": SESSION_ID, "Urls": {}})

        assert svc.playback(SESSION_ID) is None

    def test_transcript_url(self, svc, http_service):
        http_service.get.return_value = api_response(
            {
                "Id": SESSION_ID,
                "Urls": {"CaptionDownloadUrl": "https://captions.example.com/1"},
            }
        )

        assert svc.transcript_url(SESSION_ID) == "https://captions.example.com/1"

    @pytest.mark.parametrize("urls", [{}, {"CaptionDownloadUrl": None}])
    def test_transcript_url_when_there_is_no_transcript(self, svc, http_service, urls):
        http_service.get.return_value = api_response({"Id": SESSION_ID, "Urls": urls})

        assert svc.transcript_url(SESSION_ID) is None

    def test_fetch_transcript(self, svc, http_service):
        responses = [
            api_response(
                {
                    "Id": SESSION_ID,
                    "Urls": {"CaptionDownloadUrl": "https://captions.example.com/1"},
                }
            ),
            factories.requests.Response(
                status_code=200, raw="1\n00:00:01,000 --> 00:00:02,000\nHi\n"
            ),
        ]
        http_service.get.side_effect = responses

        assert svc.fetch_transcript(SESSION_ID) == (
            "1\n00:00:01,000 --> 00:00:02,000\nHi\n"
        )
        http_service.get.assert_called_with(
            "https://captions.example.com/1",
            headers={"Authorization": "Bearer the_service_token"},
        )

    def test_fetch_transcript_when_there_is_no_transcript(self, svc, http_service):
        http_service.get.return_value = api_response({"Id": SESSION_ID, "Urls": {}})

        assert svc.fetch_transcript(SESSION_ID) is None

    def test_it_only_fetches_one_service_token(self, svc, http_service):
        http_service.get.return_value = api_response({"Id": SESSION_ID, "Urls": {}})

        svc.playback(SESSION_ID)
        svc.transcript_url(SESSION_ID)

        assert http_service.post.call_count == 1

    def test_it_fetches_the_service_token_with_the_install_credentials(
        self, svc, http_service, client_secret
    ):
        http_service.get.return_value = api_response({"Id": SESSION_ID, "Urls": {}})

        svc.playback(SESSION_ID)

        http_service.post.assert_called_once_with(
            f"https://{HOST}/Panopto/oauth2/connect/token",
            data={"grant_type": "client_credentials", "scope": "api"},
            auth=("the_client_id", client_secret),
        )

    def listing_handler(self):
        """Return a handler for the two listing calls `list_media` makes."""

        def handler(url, **_kwargs):
            page = int(url.rsplit("=", 1)[1])
            if page > 0:
                return api_response({"Results": []})

            if "children" in url:
                return api_response(
                    {
                        "Results": [
                            {"Id": "folder_1", "Name": "A folder"},
                            {"Id": "folder_2", "Name": None},
                        ]
                    }
                )

            return api_response(
                {
                    "Results": [
                        {
                            "Id": SESSION_ID,
                            "Name": "A video",
                            "Duration": 120.0,
                            "StartTime": "2024-01-01T00:00:00Z",
                            "Urls": {
                                "ThumbnailUrl": "https://thumbnails.example.com/1"
                            },
                        },
                        {
                            "Id": "session_2",
                            "Name": None,
                            "Duration": None,
                            "StartTime": None,
                            "Urls": {"ThumbnailUrl": None},
                        },
                    ]
                }
            )

        return handler

    @pytest.fixture
    def svc(self, pyramid_request, http_service, aes_service):
        return PanoptoService(
            pyramid_request,
            pyramid_request.lti_user.application_instance,
            http_service=http_service,
            aes_service=aes_service,
        )

    @pytest.fixture
    def oauth_http_service(self):
        return create_autospec(OAuthHTTPService, spec_set=True, instance=True)

    @pytest.fixture(autouse=True)
    def oauth_http_factory(self, oauth_http_service, patch):
        factory = patch("lms.services.video.panopto.oauth_http_factory")
        factory.return_value = oauth_http_service
        return factory

    @pytest.fixture(autouse=True)
    def http_service(self, http_service):
        http_service.post.return_value = api_response(
            {"access_token": "the_service_token"}
        )
        return http_service

    @pytest.fixture
    def client_secret(self, pyramid_request, aes_service):
        return pyramid_request.lti_user.application_instance.settings.get_secret(
            aes_service, "panopto", "client_secret"
        )

    @pytest.fixture
    def panopto_settings(self, pyramid_request, aes_service):
        application_instance = pyramid_request.lti_user.application_instance
        application_instance.settings.set("panopto", "host", HOST)
        application_instance.settings.set("panopto", "client_id", "the_client_id")
        application_instance.settings.set_secret(
            aes_service, "panopto", "client_secret", "the_client_secret"
        )


@pytest.mark.usefixtures("aes_service", "http_service")
class TestFactories:
    def test_factory(self, pyramid_request, PanoptoService):
        result = factory(sentinel.context, pyramid_request)

        PanoptoService.assert_called_once_with(
            pyramid_request,
            pyramid_request.lti_user.application_instance,
            http_service=Any(),
            aes_service=Any(),
        )
        assert result == PanoptoService.return_value

    def test_panopto_service_for(self, pyramid_request, PanoptoService):
        application_instance = factories.ApplicationInstance()

        result = panopto_service_for(pyramid_request, application_instance)

        PanoptoService.assert_called_once_with(
            pyramid_request,
            application_instance,
            http_service=Any(),
            aes_service=Any(),
        )
        assert result == PanoptoService.return_value

    @pytest.fixture(autouse=True)
    def PanoptoService(self, patch):
        return patch("lms.services.video.panopto.PanoptoService")
