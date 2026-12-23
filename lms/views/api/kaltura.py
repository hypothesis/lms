"""Views for listing Kaltura videos.
"""

from pyramid.view import view_config

from lms.security import Permissions
from lms.services.video import KalturaService


@view_config(
    request_method="GET",
    route_name="kaltura_api.media.list",
    renderer="json",
    permission=Permissions.API,
)
def list_media(request):
    return request.find_service(KalturaService).list_media()


@view_config(
    request_method="GET",
    route_name="kaltura_api.categories.media.list",
    renderer="json",
    permission=Permissions.API,
)
def list_category(request):
    return request.find_service(KalturaService).list_media(
        request.matchdict["category_id"]
    )
