from lms.product.blackboard import Blackboard
from lms.product.canvas import Canvas
from lms.product.d2l import D2L
from lms.services import JSTORService, VitalSourceService, YouTubeService
from lms.services.video import KalturaService, PanoptoService


class FilePickerConfig:
    """Config generation for specific file pickers."""

    @classmethod
    def d2l_config(cls, request, _application_instance):
        """Get D2L files config."""
        files_enabled = (
            request.product.family == D2L.family
            and request.product.settings.files_enabled
        )
        config = {"enabled": files_enabled}
        if files_enabled:
            config["listFiles"] = {
                "authUrl": request.route_url(D2L.route.oauth2_authorize),
                "path": request.route_path(
                    "d2l_api.courses.files.list",
                    course_id=request.lti_params.get("context_id"),
                ),
            }

        return config

    @classmethod
    def blackboard_config(cls, request, application_instance):
        """Get Blackboard files config."""
        files_enabled = application_instance.settings.get("blackboard", "files_enabled")

        config = {"enabled": files_enabled}
        if files_enabled:
            config["listFiles"] = {
                "authUrl": request.route_url(Blackboard.route.oauth2_authorize),
                "path": request.route_path(
                    "blackboard_api.courses.files.list",
                    course_id=request.lti_params.get("context_id"),
                ),
            }

        return config

    @classmethod
    def moodle_config(cls, request, application_instance):
        ai_settings = application_instance.settings
        files_enabled = ai_settings.get_setting(
            ai_settings.fields[ai_settings.Settings.MOODLE_FILES_ENABLED]
        )
        pages_enabled = ai_settings.get_setting(
            ai_settings.fields[ai_settings.Settings.MOODLE_PAGES_ENABLED]
        )

        config = {"enabled": files_enabled, "pagesEnabled": pages_enabled}
        course_id = request.lti_params.get("context_id")
        if files_enabled:
            config["listFiles"] = {
                "authUrl": None,
                "path": request.route_path(
                    "moodle_api.courses.files.list",
                    course_id=course_id,
                ),
            }

        if pages_enabled:
            config["listPages"] = {
                "authUrl": None,
                "path": request.route_path(
                    "moodle_api.courses.pages.list", course_id=course_id
                ),
            }

        return config

    @classmethod
    def canvas_config(cls, request, application_instance):
        """Get Canvas files config."""

        files_enabled = application_instance.settings.get("canvas", "files_enabled")
        pages_enabled = application_instance.settings.get("canvas", "pages_enabled")

        course_id = request.lti_params.get("custom_canvas_course_id")
        config = {
            "enabled": files_enabled,
            "pagesEnabled": pages_enabled,
            "foldersEnabled": application_instance.settings.get(
                "canvas", "folders_enabled"
            ),
            "listFiles": {
                "authUrl": request.route_url(Canvas.route.oauth2_authorize),
                "path": request.route_path(
                    "canvas_api.courses.files.list", course_id=course_id
                ),
            },
        }

        if pages_enabled:
            config["listPages"] = {
                "authUrl": request.route_url(Canvas.route.oauth2_authorize),
                "path": request.route_path(
                    "canvas_api.courses.pages.list", course_id=course_id
                ),
            }

        return config

    @classmethod
    def canvas_studio_config(cls, request, application_instance):
        enabled = (
            application_instance.settings.get("canvas_studio", "client_id") is not None
        )

        if not enabled:
            return {"enabled": False}

        return {
            "enabled": True,
            "listMedia": {
                "authUrl": request.route_url("canvas_studio_api.oauth.authorize"),
                "path": request.route_path("canvas_studio_api.media.list"),
            },
        }

    @classmethod
    def panopto_config(cls, request, application_instance):
        if not PanoptoService.enabled_for(application_instance):
            return {"enabled": False}

        return {
            "enabled": True,
            "listMedia": {
                "authUrl": request.route_url("panopto_api.oauth.authorize"),
                "path": request.route_path("panopto_api.media.list"),
            },
        }

    @classmethod
    def kaltura_config(cls, request, application_instance):
        if not KalturaService.enabled_for(application_instance):
            return {"enabled": False}

        return {
            "enabled": True,
            "listMedia": {
                # Kaltura authenticates with the install's own credentials, so
                # unlike the other providers there is nothing to authorize.
                "authUrl": None,
                "path": request.route_path("kaltura_api.media.list"),
            },
        }

    @classmethod
    def google_files_config(cls, request, application_instance):
        """Get Google file picker config."""
        enabled = application_instance.settings.get(
            "google_drive", "files_enabled", default=True
        )
        if not enabled:
            return {"enabled": False}

        return {
            "enabled": True,
            "clientId": request.registry.settings["google_client_id"],
            "developerKey": request.registry.settings["google_developer_key"],
            # Get the URL of the top-most page that the LMS app is running in.
            # The frontend has to pass this to Google Picker, otherwise Google
            # Picker refuses to launch in an iframe.
            "origin": request.lti_params.get(
                "custom_canvas_api_domain", application_instance.lms_url
            ),
        }

    @classmethod
    def microsoft_onedrive(cls, request, application_instance):
        enabled = application_instance.settings.get(
            "microsoft_onedrive", "files_enabled", default=True
        )
        if not enabled:
            return {"enabled": False}

        return {
            "enabled": True,
            "clientId": request.registry.settings["onedrive_client_id"],
            "redirectURI": request.route_url("onedrive.filepicker.redirect_uri"),
        }

    @classmethod
    def vitalsource_config(cls, request, _application_instance):
        """Get VitalSource config."""

        svc = request.find_service(VitalSourceService)
        return {
            "enabled": svc.enabled,
        }

    @classmethod
    def jstor_config(cls, request, _application_instance):
        """Get JSTOR config."""

        return {"enabled": request.find_service(JSTORService).enabled}

    @classmethod
    def youtube_config(cls, request, _application_instance):
        return {"enabled": request.find_service(YouTubeService).enabled}
