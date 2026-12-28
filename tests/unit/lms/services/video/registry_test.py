from unittest.mock import sentinel

import pytest

from lms.services.video import (
    VideoUnavailableError,
    enabled_video_providers,
    video_provider_by_scheme,
    video_provider_for,
    video_provider_for_scheme,
    video_provider_scheme,
)
from lms.services.video.panopto import PanoptoService
from tests import factories


class TestVideoUnavailableError:
    def test_it(self):
        error = VideoUnavailableError("panopto", "Nope")

        assert error.error_code == "panopto_video_unavailable"
        assert error.message == "Nope"


@pytest.mark.parametrize(
    ("document_url", "expected"),
    [
        ("panopto://media/123", "panopto"),
        ("canvas-studio://media/4", None),
        ("https://example.com/video.mp4", None),
        ("not a url", None),
    ],
)
def test_video_provider_scheme(document_url, expected):
    assert video_provider_scheme(document_url) == expected


@pytest.mark.usefixtures("panopto_service")
class TestVideoProviderFor:
    def test_it(self, pyramid_request, panopto_service):
        assert (
            video_provider_for(pyramid_request, "panopto://media/123")
            is panopto_service
        )

    def test_it_returns_None_for_an_unregistered_scheme(self, pyramid_request):
        assert video_provider_for(pyramid_request, "https://example.com") is None


@pytest.mark.usefixtures("panopto_service")
class TestVideoProviderByScheme:
    def test_it(self, pyramid_request, panopto_service):
        assert video_provider_by_scheme(pyramid_request, "panopto") is panopto_service

    def test_it_returns_None_for_an_unregistered_scheme(self, pyramid_request):
        assert video_provider_by_scheme(pyramid_request, "vimeo") is None


class TestEnabledVideoProviders:
    def test_it(self):
        application_instance = factories.ApplicationInstance()
        application_instance.settings.set("panopto", "host", "panopto.example.com")
        application_instance.settings.set("panopto", "client_id", "the_client_id")

        assert list(enabled_video_providers(application_instance)) == ["panopto"]

    def test_it_leaves_out_providers_that_are_not_configured(self):
        assert enabled_video_providers(factories.ApplicationInstance()) == {}


@pytest.mark.usefixtures("aes_service", "http_service")
class TestVideoProviderForScheme:
    def test_it(self, pyramid_request):
        application_instance = factories.ApplicationInstance()

        provider = video_provider_for_scheme(
            pyramid_request, "panopto", application_instance
        )

        assert isinstance(provider, PanoptoService)

    def test_it_returns_None_for_an_unregistered_scheme(self, pyramid_request):
        assert (
            video_provider_for_scheme(
                pyramid_request, "vimeo", sentinel.application_instance
            )
            is None
        )
