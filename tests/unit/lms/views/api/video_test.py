import pytest
from h_vialib.secure import ViaSecureURL
from pyramid.httpexceptions import HTTPNotFound, HTTPUnauthorized

import lms.views.api.video as views
from lms.services.video import VideoPlayback, VideoUnavailableError


@pytest.mark.usefixtures("assignment_service")
class TestViaURL:
    def test_it(self, pyramid_request, provider, via_video_url, transcript_url):
        result = views.via_url(pyramid_request)

        provider.media_id_from_url.assert_called_once_with("panopto://media/123")
        provider.canonical_url.assert_called_once_with("the_media_id")
        via_video_url.assert_called_once_with(
            pyramid_request,
            provider.canonical_url.return_value,
            "https://panopto.example.com/embed",
            transcript_url.return_value,
            player="panopto",
        )
        assert result == {"via_url": via_video_url.return_value}

    def test_it_launches_without_a_transcript(
        self, pyramid_request, provider, via_video_url
    ):
        provider.transcript_url.return_value = None

        views.via_url(pyramid_request)

        via_video_url.assert_called_once_with(
            pyramid_request,
            provider.canonical_url.return_value,
            "https://panopto.example.com/embed",
            None,
            player="panopto",
        )

    def test_it_raises_if_the_video_cannot_be_played(self, pyramid_request, provider):
        provider.playback.return_value = None

        with pytest.raises(VideoUnavailableError) as exc_info:
            views.via_url(pyramid_request)

        assert exc_info.value.error_code == "panopto_video_unavailable"

    def test_it_raises_if_there_is_no_provider(
        self, pyramid_request, video_provider_for
    ):
        video_provider_for.return_value = None

        with pytest.raises(HTTPNotFound):
            views.via_url(pyramid_request)

    def test_it_raises_if_the_document_url_has_no_media_id(
        self, pyramid_request, provider
    ):
        provider.media_id_from_url.return_value = None

        with pytest.raises(HTTPNotFound):
            views.via_url(pyramid_request)

    @pytest.fixture(autouse=True)
    def assignment(self, assignment_service):
        assignment = assignment_service.get_assignment.return_value
        assignment.document_url = "panopto://media/123"
        return assignment

    @pytest.fixture
    def provider(self, video_provider_for):
        provider = video_provider_for.return_value
        provider.scheme = "panopto"
        provider.media_id_from_url.return_value = "the_media_id"
        provider.playback.return_value = VideoPlayback(
            player="panopto", url="https://panopto.example.com/embed"
        )
        provider.transcript_url.return_value = "https://panopto.example.com/captions"
        return provider

    @pytest.fixture(autouse=True)
    def video_provider_for(self, patch):
        return patch("lms.views.api.video.video_provider_for")

    @pytest.fixture(autouse=True)
    def via_video_url(self, patch):
        return patch("lms.views.api.video.via_video_url")

    @pytest.fixture(autouse=True)
    def transcript_url(self, patch):
        return patch("lms.views.api.video._transcript_url")


class TestListMedia:
    def test_it(self, pyramid_request, provider, video_provider_by_scheme):
        pyramid_request.matchdict["scheme"] = "panopto"

        result = views.list_media(pyramid_request)

        video_provider_by_scheme.assert_called_once_with(pyramid_request, "panopto")
        provider.list_media.assert_called_once_with(None)
        assert result == provider.list_media.return_value

    def test_it_lists_a_folder(self, pyramid_request, provider):
        pyramid_request.matchdict.update(scheme="panopto", folder_id="folder_1")

        result = views.list_media(pyramid_request)

        provider.list_media.assert_called_once_with("folder_1")
        assert result == provider.list_media.return_value

    def test_it_404s_for_an_unregistered_scheme(
        self, pyramid_request, video_provider_by_scheme
    ):
        pyramid_request.matchdict["scheme"] = "vimeo"
        video_provider_by_scheme.return_value = None

        with pytest.raises(HTTPNotFound):
            views.list_media(pyramid_request)

    @pytest.fixture
    def provider(self, video_provider_by_scheme):
        return video_provider_by_scheme.return_value

    @pytest.fixture
    def video_provider_by_scheme(self, patch):
        return patch("lms.views.api.video.video_provider_by_scheme")


class TestTranscriptURL:
    def test_it_signs_the_url(self, pyramid_request):
        url = views._transcript_url(pyramid_request, "panopto", "the_media_id")  # noqa: SLF001

        assert "exp" in ViaSecureURL(
            pyramid_request.registry.settings["via_secret"]
        ).verify(url)
        assert "media_id=the_media_id" in url
        assert "scheme=panopto" in url


@pytest.mark.usefixtures("application_instance_service")
class TestTranscript:
    def test_it(self, pyramid_request, provider):
        response = views.transcript(pyramid_request)

        provider.fetch_transcript.assert_called_once_with("the_media_id")
        assert response.text == "WEBVTT\n"
        assert response.content_type == "text/plain"

    def test_it_looks_up_the_provider_for_the_signed_application_instance(
        self,
        pyramid_request,
        application_instance_service,
        video_provider_for_scheme,
    ):
        views.transcript(pyramid_request)

        application_instance_service.get_by_id.assert_called_once_with(123)
        video_provider_for_scheme.assert_called_once_with(
            pyramid_request,
            "panopto",
            application_instance_service.get_by_id.return_value,
        )

    def test_it_rejects_an_unsigned_request(self, pyramid_request):
        pyramid_request.url = "http://example.com/api/video/transcript"

        with pytest.raises(HTTPUnauthorized):
            views.transcript(pyramid_request)

    def test_it_404s_for_an_unregistered_scheme(
        self, pyramid_request, video_provider_for_scheme
    ):
        video_provider_for_scheme.return_value = None

        with pytest.raises(HTTPNotFound):
            views.transcript(pyramid_request)

    def test_it_404s_when_there_is_no_transcript(self, pyramid_request, provider):
        provider.fetch_transcript.return_value = None

        with pytest.raises(HTTPNotFound):
            views.transcript(pyramid_request)

    @pytest.fixture(autouse=True)
    def signed_request(self, pyramid_request):
        """Make the request look like the one Via sends back to us."""
        url = views._transcript_url(pyramid_request, "panopto", "the_media_id")  # noqa: SLF001
        url = url.replace(
            f"application_instance_id={pyramid_request.lti_user.application_instance.id}",
            "application_instance_id=123",
        )
        signed = ViaSecureURL(pyramid_request.registry.settings["via_secret"]).create(
            url.split("&via.sec=")[0]
        )
        pyramid_request.url = signed
        pyramid_request.GET.update(
            dict(
                pair.split("=", 1)
                for pair in signed.split("?", 1)[1].split("&")
                if "=" in pair
            )
        )
        return signed

    @pytest.fixture
    def provider(self, video_provider_for_scheme):
        provider = video_provider_for_scheme.return_value
        provider.fetch_transcript.return_value = "WEBVTT\n"
        return provider

    @pytest.fixture(autouse=True)
    def video_provider_for_scheme(self, patch):
        return patch("lms.views.api.video.video_provider_for_scheme")
