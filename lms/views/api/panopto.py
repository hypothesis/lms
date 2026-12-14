"""Views for authorizing with Panopto and listing videos.

See `PanoptoService` for more details.
"""

from pyramid.httpexceptions import HTTPFound
from pyramid.view import exception_view_config, view_config

from lms.security import Permissions
from lms.services.video import PanoptoService
from lms.validation.authentication import OAuthCallbackSchema


@view_config(
    request_method="GET",
    route_name="panopto_api.oauth.authorize",
    permission=Permissions.API,
)
def authorize(request):
    state = OAuthCallbackSchema(request).state_param()
    auth_url = request.find_service(PanoptoService).authorization_url(state)

    return HTTPFound(location=auth_url)


@view_config(
    request_method="GET",
    route_name="panopto_api.oauth.callback",
    permission=Permissions.API,
    renderer="lms:templates/api/oauth2/redirect.html.jinja2",
    schema=OAuthCallbackSchema,
)
def oauth2_redirect(request):
    request.find_service(PanoptoService).get_access_token(request.parsed_params["code"])
    return {}


@exception_view_config(
    request_method="GET",
    route_name="panopto_api.oauth.callback",
    renderer="lms:templates/api/oauth2/redirect_error.html.jinja2",
)
@exception_view_config(
    request_method="GET",
    route_name="panopto_api.oauth.authorize",
    renderer="lms:templates/api/oauth2/redirect_error.html.jinja2",
)
def oauth2_redirect_error(request):
    request.context.js_config.enable_oauth2_redirect_error_mode(
        auth_route="panopto_api.oauth.authorize"
    )

    return {}


@view_config(
    request_method="GET",
    route_name="panopto_api.media.list",
    renderer="json",
    permission=Permissions.API,
)
def list_media(request):
    return request.find_service(PanoptoService).list_media()


@view_config(
    request_method="GET",
    route_name="panopto_api.folders.media.list",
    renderer="json",
    permission=Permissions.API,
)
def list_folder(request):
    return request.find_service(PanoptoService).list_media(
        request.matchdict["folder_id"]
    )
