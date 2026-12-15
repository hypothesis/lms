from unittest.mock import create_autospec, patch, sentinel

import pytest

from lms.models.lti_params import TARGET_LINK_URI_CLAIM
from lms.product.canvas._plugin.misc import CanvasMiscPlugin
from lms.resources._js_config import JSConfig
from tests import factories


class TestCanvasMiscPlugin:
    def test_deep_linking_prompt_for_title(self, plugin):
        assert not plugin.deep_linking_prompt_for_title

    @pytest.mark.parametrize("is_gradable", [True, False])
    @pytest.mark.parametrize("is_learner", [True, False])
    @pytest.mark.parametrize("grading_id", [None, sentinel.grading_id])
    @pytest.mark.parametrize("focused_user", [None, sentinel.focused_user])
    def test_post_launch_assignment_hook(
        self,
        request,
        plugin,
        js_config,
        pyramid_request,
        is_gradable,
        is_learner,
        grading_id,
        focused_user,
        is_assignment_gradable,
    ):
        assignment = factories.Assignment()
        pyramid_request.lti_params["lis_result_sourcedid"] = grading_id
        pyramid_request.POST["focused_user"] = focused_user
        is_assignment_gradable.return_value = is_gradable
        if is_learner:
            request.getfixturevalue("user_is_learner")

        plugin.post_launch_assignment_hook(pyramid_request, js_config, assignment)

        if is_gradable and is_learner and grading_id:
            js_config.add_canvas_speedgrader_settings.assert_called_once_with(
                assignment.document_url
            )
        else:
            js_config.add_canvas_speedgrader_settings.assert_not_called()

        if focused_user:
            js_config.set_focused_user.assert_called_once_with(focused_user)
        else:
            js_config.set_focused_user.assert_not_called()

    def test_post_launch_assignment_hook_ignores_the_query_string(
        self, plugin, js_config, pyramid_request
    ):
        unsigned = {"focused_user": "FROM_QUERY"}
        pyramid_request.GET = pyramid_request.params = unsigned
        pyramid_request.POST = {}

        plugin.post_launch_assignment_hook(
            pyramid_request, js_config, factories.Assignment()
        )

        js_config.set_focused_user.assert_not_called()

    def test_get_assignment_configuration_ignores_group_set_in_the_query_string(
        self, plugin, pyramid_request
    ):
        unsigned = {"group_set": "FROM_QUERY"}
        pyramid_request.GET = pyramid_request.params = unsigned
        pyramid_request.POST = {}

        config = plugin.get_assignment_configuration(pyramid_request, None, None)

        assert config["group_set_id"] is None

    def test_get_assignment_configuration_with_auto_grading_config(
        self, plugin, pyramid_request
    ):
        pyramid_request.params["auto_grading_config"] = '{"some":"value"}'
        config = plugin.get_assignment_configuration(
            pyramid_request, sentinel.assignment, sentinel.historical_assignment
        )

        assert config == {
            "document_url": None,
            "group_set_id": None,
            "auto_grading_config": {"some": "value"},
        }

    def test_get_assignment_configuration_with_checkpoint(
        self, plugin, pyramid_request
    ):
        pyramid_request.params["checkpoint_enabled"] = "true"

        config = plugin.get_assignment_configuration(
            pyramid_request, sentinel.assignment, sentinel.historical_assignment
        )

        assert config["checkpoint_enabled"] is True

    def test_get_assignment_configuration_with_due_date(self, plugin, pyramid_request):
        pyramid_request.params["due_date"] = "2026-07-01T12:00:00+00:00"

        config = plugin.get_assignment_configuration(
            pyramid_request, sentinel.assignment, sentinel.historical_assignment
        )

        assert config["due_date"] == "2026-07-01T12:00:00+00:00"

    def test_get_assignment_configuration(self, plugin, pyramid_request):
        config = plugin.get_assignment_configuration(
            pyramid_request, sentinel.assignment, sentinel.historical_assignment
        )

        assert config == {"document_url": None, "group_set_id": None}

    @pytest.mark.parametrize(
        "url,expected",
        (
            (None, None),
            # URL encoded paths
            (
                "https%3A%2F%2Fexample.com%2Fpath%3Fparam%3Dvalue",
                "https://example.com/path?param=value",
            ),
            (
                "http%3A%2F%2Fexample.com%2Fpath%3Fparam%3Dvalue",
                "http://example.com/path?param=value",
            ),
            (
                "HTTP%3a%2F%2Fexample.com%2Fpath%3Fparam%3Dvalue",
                "HTTP://example.com/path?param=value",
            ),
            (
                "canvas%3A%2F%2Ffile%2Fcourse_id%2FCOURSE_ID%2Ffile_if%2FFILE_ID",
                "canvas://file/course_id/COURSE_ID/file_if/FILE_ID",
            ),
            (
                "jstor%3A%2F%2FDOI",
                "jstor://DOI",
            ),
            (
                "vitalsource%3A%2F%2Fbook%2FbookID%2FL-999-70469%2Fcfi%2F%2F6%2F8",
                "vitalsource://book/bookID/L-999-70469/cfi//6/8",
            ),
            # Non-URL encoded paths
            (
                "https://example.com/path?param=value",
                "https://example.com/path?param=value",
            ),
            (
                "http://example.com/path?param=%25foo%25",
                "http://example.com/path?param=%25foo%25",
            ),
            (
                "canvas://file/course_id/COURSE_ID/file_if/FILE_ID",
                "canvas://file/course_id/COURSE_ID/file_if/FILE_ID",
            ),
            ("jstor://DOI", "jstor://DOI"),
            (
                "vitalsource://book/bookID/L-999-70469/cfi//6/8",
                "vitalsource://book/bookID/L-999-70469/cfi//6/8",
            ),
            # Unknown but valid (RFC3986) schemas get decoded
            (
                "j5-tor.r%3A%2F%2FDOI",
                "j5-tor.r://DOI",
            ),
            # Invalid schemas don't get decoded
            (
                "1stor%3A%2F%2FDOI",
                "1stor%3A%2F%2FDOI",
            ),
        ),
    )
    def test_get_assignment_configuration_with_deeplinking_url(
        self, plugin, pyramid_request, url, expected
    ):
        if url:
            pyramid_request.params["url"] = url

        config = plugin.get_assignment_configuration(
            pyramid_request, sentinel.assignment, sentinel.historical_assignment
        )

        assert config == {"document_url": expected, "group_set_id": None}

    def test_get_assignment_configuration_with_canvas_files(
        self, plugin, pyramid_request
    ):
        pyramid_request.params["canvas_file"] = "any"
        pyramid_request.params["file_id"] = "FILE_ID"
        pyramid_request.lti_params["custom_canvas_course_id"] = "COURSE_ID"

        assert (
            plugin.get_assignment_configuration(
                pyramid_request, sentinel.assignment, sentinel.historical_assignment
            )["document_url"]
            == "canvas://file/course/COURSE_ID/file_id/FILE_ID"
        )

    @pytest.mark.parametrize("cfi", (None, sentinel.cfi))
    def test_get_assignment_configuration_url_with_legacy_vitalsource_book(
        self, plugin, pyramid_request, VSBookLocation, cfi
    ):
        pyramid_request.params["vitalsource_book"] = "any"
        pyramid_request.params["book_id"] = sentinel.book_id
        if cfi:
            pyramid_request.params["cfi"] = cfi

        result = plugin.get_assignment_configuration(
            pyramid_request, sentinel.assignment, sentinel.historical_assignment
        )["document_url"]

        VSBookLocation.assert_called_once_with(book_id=sentinel.book_id, cfi=cfi)
        assert result == VSBookLocation.return_value.document_url

    def test_get_deeplinking_launch_url(self, plugin, pyramid_request):
        config = {"param": "value"}

        assert (
            plugin.get_deeplinking_launch_url(pyramid_request, config)
            == "http://example.com/lti_launches?param=value"
        )

    @pytest.mark.parametrize(
        "parameter", ["group_set", "auto_grading_config", "url", "due_date"]
    )
    @pytest.mark.parametrize("request_param", (None, sentinel.from_url))
    @pytest.mark.parametrize("custom_param", (None, sentinel.from_custom))
    def test_get_deep_linked_assignment_configuration(
        self, plugin, pyramid_request, request_param, custom_param, parameter
    ):
        pyramid_request.params[parameter] = request_param
        pyramid_request.lti_params[f"custom_{parameter}"] = custom_param

        result = plugin.get_deep_linked_assignment_configuration(pyramid_request)

        if request_param:
            assert result[parameter] == sentinel.from_url
        elif custom_param:
            assert result[parameter] == sentinel.from_custom
        else:
            assert parameter not in result

    @pytest.mark.parametrize(
        "parameter",
        ["group_set", "auto_grading_config", "checkpoint_enabled", "url", "due_date"],
    )
    def test_get_deep_linked_assignment_configuration_ignores_the_query_string(
        self, plugin, pyramid_request, parameter
    ):
        pyramid_request.GET = {parameter: "FROM_QUERY"}
        pyramid_request.POST = {}

        assert not plugin.get_deep_linked_assignment_configuration(pyramid_request)

    def test_get_deep_linked_assignment_configuration_v13(
        self, plugin, pyramid_request
    ):
        pyramid_request.lti_jwt = {
            TARGET_LINK_URI_CLAIM: "https://example.com/lti_launches?url=FROM_JWT"
        }
        pyramid_request.GET = {"url": "FROM_QUERY", "group_set": "FROM_QUERY"}
        pyramid_request.POST = {"url": "FROM_BODY", "group_set": "FROM_BODY"}

        assert plugin.get_deep_linked_assignment_configuration(pyramid_request) == {
            "url": "FROM_JWT"
        }

    @pytest.mark.parametrize(
        "post,expected", [({}, False), ({"learner_canvas_user_id": "ID"}, True)]
    )
    def test_is_speed_grader_launch(self, post, expected, plugin, pyramid_request):
        pyramid_request.POST = post
        pyramid_request.GET = {"learner_canvas_user_id": "ID"}

        assert plugin.is_speed_grader_launch(pyramid_request) == expected

    def test_speed_grader_resource_link_id_when_not_speed_grader(
        self, plugin, pyramid_request
    ):
        pyramid_request.POST = {}
        pyramid_request.GET = {"resource_link_id": "ID", "learner_canvas_user_id": "1"}

        assert not plugin.speed_grader_resource_link_id(pyramid_request, {})

    @pytest.mark.parametrize(
        "resource_link_id,expected",
        [
            ("RIGHT_RESOURCE_LINK_ID", "RIGHT_RESOURCE_LINK_ID"),
            # Not an assignment of the course
            ("OTHER", None),
        ],
    )
    def test_speed_grader_resource_link_id_v13(
        self,
        plugin,
        pyramid_request,
        speed_grader_lti_params,
        assignment,
        resource_link_id,
        expected,
    ):
        pyramid_request.lti_jwt = {
            TARGET_LINK_URI_CLAIM: f"https://example.com/lti_launches?learner_canvas_user_id=1&resource_link_id={resource_link_id}"
        }
        # Never from the query string in LTI 1.3
        pyramid_request.GET = {"resource_link_id": assignment.resource_link_id}

        assert (
            plugin.speed_grader_resource_link_id(
                pyramid_request, speed_grader_lti_params
            )
            == expected
        )

    def test_speed_grader_resource_link_id_v11(
        self, plugin, speed_grader_request, speed_grader_lti_params, assignment
    ):
        assert (
            plugin.speed_grader_resource_link_id(
                speed_grader_request, speed_grader_lti_params
            )
            == assignment.resource_link_id
        )

    def test_speed_grader_resource_link_id_v11_without_resource_link_id(
        self, plugin, speed_grader_request, speed_grader_lti_params
    ):
        del speed_grader_request.GET["resource_link_id"]

        assert not plugin.speed_grader_resource_link_id(
            speed_grader_request, speed_grader_lti_params
        )

    @pytest.mark.parametrize(
        "lti_param,resource_link_id",
        [
            # An assignment of another course
            ("context_id", None),
            # An assignment of another LMS
            ("tool_consumer_instance_guid", None),
            # Not an assignment
            (None, "UNKNOWN"),
        ],
    )
    def test_speed_grader_resource_link_id_v11_from_another_course(
        self,
        plugin,
        speed_grader_request,
        speed_grader_lti_params,
        lti_param,
        resource_link_id,
    ):
        if lti_param:
            speed_grader_lti_params[lti_param] = "OTHER"
        if resource_link_id:
            speed_grader_request.GET["resource_link_id"] = resource_link_id

        assert not plugin.speed_grader_resource_link_id(
            speed_grader_request, speed_grader_lti_params
        )

    def test_speed_grader_resource_link_id_v11_without_a_course(
        self, plugin, speed_grader_request, speed_grader_lti_params, assignment
    ):
        assignment.course = None
        speed_grader_request.db.flush()

        assert not plugin.speed_grader_resource_link_id(
            speed_grader_request, speed_grader_lti_params
        )

    @pytest.fixture
    def assignment(self, db_session):
        assignment = factories.Assignment(
            resource_link_id="RIGHT_RESOURCE_LINK_ID",
            tool_consumer_instance_guid="GUID",
            course=factories.Course(lms_id="CONTEXT_ID"),
        )
        db_session.flush()
        return assignment

    @pytest.fixture
    def speed_grader_lti_params(self):
        return {
            "resource_link_id": "WRONG_RESOURCE_LINK_ID",
            "tool_consumer_instance_guid": "GUID",
            "context_id": "CONTEXT_ID",
        }

    @pytest.fixture
    def speed_grader_request(self, pyramid_request, assignment):
        pyramid_request.POST = {"learner_canvas_user_id": "1"}
        pyramid_request.GET = {"resource_link_id": assignment.resource_link_id}
        return pyramid_request

    def test_factory(self, pyramid_request):
        plugin = CanvasMiscPlugin.factory(sentinel.context, pyramid_request)
        assert isinstance(plugin, CanvasMiscPlugin)

    @pytest.fixture
    def plugin(self):
        return CanvasMiscPlugin()

    @pytest.fixture
    def js_config(self):
        return create_autospec(JSConfig, spec_set=True, instance=True)

    @pytest.fixture
    def VSBookLocation(self, patch):
        return patch("lms.product.canvas._plugin.misc.VSBookLocation")

    @pytest.fixture
    def is_assignment_gradable(self, plugin):
        with patch.object(plugin, "is_assignment_gradable") as is_assignment_gradable:
            yield is_assignment_gradable
