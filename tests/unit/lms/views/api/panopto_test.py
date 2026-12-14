import pytest
from h_matchers import Any
from pyramid.httpexceptions import HTTPFound

import lms.views.api.panopto as views


@pytest.mark.usefixtures("panopto_service")
class TestAuthorize:
    def test_it(self, pyramid_request, panopto_service, OAuthCallbackSchema):
        result = views.authorize(pyramid_request)

        OAuthCallbackSchema.assert_called_with(pyramid_request)
        panopto_service.authorization_url.assert_called_once_with("the-state")
        assert result == Any.instance_of(HTTPFound).with_attrs(
            {"location": panopto_service.authorization_url.return_value}
        )

    @pytest.fixture
    def OAuthCallbackSchema(self, patch):
        OAuthCallbackSchema = patch("lms.views.api.panopto.OAuthCallbackSchema")
        OAuthCallbackSchema.return_value.state_param.return_value = "the-state"
        return OAuthCallbackSchema


@pytest.mark.usefixtures("panopto_service")
class TestOAuth2Redirect:
    def test_it(self, pyramid_request, panopto_service):
        pyramid_request.parsed_params = {"code": "the_code"}

        assert views.oauth2_redirect(pyramid_request) == {}

        panopto_service.get_access_token.assert_called_once_with("the_code")


class TestOAuth2RedirectError:
    def test_it(self, pyramid_request, context):
        pyramid_request.context = context

        assert views.oauth2_redirect_error(pyramid_request) == {}

        context.js_config.enable_oauth2_redirect_error_mode.assert_called_once_with(
            auth_route="panopto_api.oauth.authorize"
        )

    @pytest.fixture
    def context(self):
        from unittest.mock import MagicMock  # noqa: PLC0415

        return MagicMock()


@pytest.mark.usefixtures("panopto_service")
class TestListMedia:
    def test_list_media(self, pyramid_request, panopto_service):
        result = views.list_media(pyramid_request)

        panopto_service.list_media.assert_called_once_with()
        assert result == panopto_service.list_media.return_value

    def test_list_folder(self, pyramid_request, panopto_service):
        pyramid_request.matchdict["folder_id"] = "folder_1"

        result = views.list_folder(pyramid_request)

        panopto_service.list_media.assert_called_once_with("folder_1")
        assert result == panopto_service.list_media.return_value
