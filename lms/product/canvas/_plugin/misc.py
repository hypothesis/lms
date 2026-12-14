import json
import logging
import re
from functools import lru_cache
from typing import TYPE_CHECKING, cast
from urllib.parse import unquote, urlencode, urlparse

from sqlalchemy import select

from lms.js_config_types import AutoGradingConfig
from lms.models import Assignment, Course
from lms.models.lti_params import launch_url_params
from lms.product.plugin.misc import AssignmentConfig, MiscPlugin
from lms.services.vitalsource import VSBookLocation

if TYPE_CHECKING:
    from lms.js_config_types import AutoGradingConfig

LOG = logging.getLogger(__name__)


class CanvasMiscPlugin(MiscPlugin):
    deep_linking_prompt_for_title = False

    def post_launch_assignment_hook(self, request, js_config, assignment):
        """
        Configure grading during a launch.

        In canvas we use Speed Grader, we configure the frontend to use it.
        """
        lti_params = request.lti_params
        lti_user = request.lti_user

        # For students in Canvas with grades to submit we need to enable
        # Speedgrader settings for gradable assignments
        # `lis_result_sourcedid` associates a specific user with an
        # assignment.
        if (
            self.is_assignment_gradable(lti_params)
            and lti_user.is_learner
            and lti_params.get("lis_result_sourcedid")
        ):
            js_config.add_canvas_speedgrader_settings(assignment.document_url)

        # We add a `focused_user` query param to the LTI launch URL
        # we send to canvas with student submissions.
        # Later, when Canvas uses these URLs to launch
        # us when a teacher grades the assignment in SpeedGrader we read that value and
        # filter the annotations on the client to only show the ones by that student.
        if focused_user := launch_url_params(request).get("focused_user"):
            js_config.set_focused_user(focused_user)

    def get_assignment_configuration(
        self,
        request,
        assignment: Assignment | None,  # noqa: ARG002
        historical_assignment: Assignment | None,  # noqa: ARG002
    ) -> AssignmentConfig:
        document_url = self._get_document_url(request)

        assignment_config = AssignmentConfig(
            document_url=document_url,
            # For canvas we add parameter to the launch URL as we don't store the
            # assignment during deep linking.
            group_set_id=launch_url_params(request).get("group_set"),
        )

        deep_linked_config = self.get_deep_linked_assignment_configuration(request)

        if auto_grading_config := deep_linked_config.get("auto_grading_config"):
            # Auto grading is a complex structure, deserialize it beforehand.
            # One config for an assignment graded as a whole, one per grading
            # phase for a paced one -- whichever the file picker sent.
            assignment_config["auto_grading_config"] = cast(
                "AutoGradingConfig | list[AutoGradingConfig]",
                json.loads(auto_grading_config),
            )

        if deep_linked_config.get("checkpoint_enabled") in ("true", True):
            assignment_config["checkpoint_enabled"] = True

        if due_date := deep_linked_config.get("due_date"):
            assignment_config["due_date"] = due_date

        return assignment_config

    @lru_cache(1)  # noqa: B019
    def _get_document_url(self, request) -> str | None:
        """
        Get the configured document for this LTI launch.

        This will try all known methods for finding out, and will return None
        if no configuration can be found.
        """
        deep_linked_parameters = self.get_deep_linked_assignment_configuration(request)

        for document_url_source in (
            self._from_deep_linking_provided_url,
            self._from_canvas_file,
            self._from_legacy_vitalsource_book,
        ):
            if document_url := document_url_source(request, deep_linked_parameters):
                return document_url

        return None

    # If the URL looks like "schema%3a" (schema:) it's double-encoded
    # https://www.rfc-editor.org/rfc/rfc3986#section-3.1
    _ENCODED_URL = re.compile("^[a-z][a-z0-9+.-]*%3a", re.IGNORECASE)

    @classmethod
    def _from_deep_linking_provided_url(cls, _request, deep_linked_configuration: dict):
        """
        Get the URL from the deep linking information.

        This is the parameter we send during deep linking configuration coming
        back to us from the LMS.
        """

        if url := deep_linked_configuration.get("url"):  # noqa: SIM102
            # Work around a bug in Canvas's handling of LTI Launch URLs in
            # SpeedGrader launches where query params get double-encoded.
            # See https://github.com/instructure/canvas-lms/issues/1486
            if cls._ENCODED_URL.match(url):
                url = unquote(url)

        return url

    @classmethod
    def _from_canvas_file(cls, request, deep_linked_configuration: dict):
        """
        Get a Canvas file URL.

        These values are ephemeral and can't be stored.
        """

        if (
            deep_linked_configuration.get("canvas_file")
            and (course_id := request.lti_params.get("custom_canvas_course_id"))
            and (file_id := deep_linked_configuration["file_id"])
        ):
            return f"canvas://file/course/{course_id}/file_id/{file_id}"

        return None

    @classmethod
    def _from_legacy_vitalsource_book(cls, _request, deep_linked_configuration: dict):
        """
        Respond to a legacy configured VitalSource assignment.

        Newer Vitalsource assignments are configured with document URLs like
        `vitalsource://...`
        """
        if deep_linked_configuration.get("vitalsource_book"):
            return VSBookLocation(
                book_id=deep_linked_configuration["book_id"],
                cfi=deep_linked_configuration.get("cfi"),
            ).document_url

        return None

    def get_deep_linked_assignment_configuration(self, request) -> dict:
        params = {}

        possible_parameters = [
            "group_set",
            "auto_grading_config",
            "checkpoint_enabled",
            "due_date",
            # VS, legacy method
            "vitalsource_book",
            "book_id",
            "cfi",
            # Canvas files
            "canvas_file",
            "file_id",
            # General document url of other types
            "url",
        ]

        # Not `request.params`: the query string of a launch isn't signed and
        # this configuration gets stored for everybody using the assignment.
        url_params = launch_url_params(request)

        for param in possible_parameters:
            if (value := url_params.get(param)) or (
                value := request.lti_params.get(f"custom_{param}")
            ):
                params[param] = value

        return params

    def get_deeplinking_launch_url(self, request, assignment_configuration: dict):
        # In canvas we point to our generic launch URL
        # and we encode the assignment configuration as query parameters.
        return (
            urlparse(request.route_url("lti_launches"))
            ._replace(query=urlencode(assignment_configuration))
            .geturl()
        )

    def is_speed_grader_launch(self, request) -> bool:
        """Check whether the current launch is a SpeedGrader one.

        SpeedGrader launches contain additional parameters that we send to canvas on student submissions.

        Those URLs are launched when:
            - An instructor selects a student in SpeedGrader itself (launched as the instructor)
            - A students selects the "submission details" option (launched as the learner)
        """
        return bool(launch_url_params(request).get("learner_canvas_user_id"))

    def speed_grader_resource_link_id(self, request, lti_params) -> str | None:
        """
        Get the right resource_link_id for a SpeedGrader launch, if this is one.

        Canvas SpeedGrader launches LTI apps with the wrong resource_link_id,
        see:

        * https://github.com/instructure/canvas-lms/issues/1952
        * https://github.com/hypothesis/lms/issues/3228

        We add the correct resource_link_id as a query param on the launch
        URLs that we submit to Canvas and use that instead of the incorrect
        resource_link_id that Canvas sends.

        :param lti_params: The LTI params of the launch, as sent by Canvas
        """
        if not self.is_speed_grader_launch(request):
            return None

        if request.lti_jwt:
            # The ID token carries the whole URL being launched, query included.
            resource_link_id = launch_url_params(request).get("resource_link_id")
        else:
            # In LTI 1.1 Canvas doesn't sign our resource_link_id query param:
            # it leaves it out of the body because the body already has a
            # (wrong) resource_link_id.
            resource_link_id = request.GET.get("resource_link_id")

        if not resource_link_id:
            return None

        # The URL of a SpeedGrader launch isn't ours alone to choose: we make
        # it from what the browser sends us when a student submits, and Canvas
        # launches any URL of ours that a member of the course asks it to. So
        # this can be any value. Only take it if it's an assignment that we
        # know belongs to the course being launched, which is Canvas's word.

        in_launched_course = request.db.scalar(
            select(Assignment.id)
            .join(Course, Assignment.course_id == Course.id)
            .where(
                Assignment.resource_link_id == resource_link_id,
                Assignment.tool_consumer_instance_guid
                == lti_params.get("tool_consumer_instance_guid"),
                Course.lms_id == lti_params.get("context_id"),
            )
        )
        if not in_launched_course:
            LOG.warning(
                "Ignoring the resource_link_id of a SpeedGrader launch:"
                " it's not an assignment of the launched course"
            )
            return None

        return resource_link_id

    @classmethod
    def factory(cls, _context, _request):
        return cls()
