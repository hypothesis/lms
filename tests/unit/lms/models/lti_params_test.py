from unittest.mock import create_autospec

import pytest
from pyramid.config import Configurator
from pyramid.request import Request

from lms.models.lti_params import (
    CLAIM_PREFIX,
    TARGET_LINK_URI_CLAIM,
    LTIParams,
    includeme,
    launch_url_params,
)
from tests import factories


class TestLTIParams:
    @pytest.mark.parametrize(
        "lti_11_key,value",
        [
            ("user_id", "USER_ID"),
            ("roles", "Instructor,Student"),
            ("tool_consumer_instance_guid", "GUID"),
            ("tool_consumer_info_product_family_code", "FAMILY_CODE"),
            ("tool_consumer_instance_contact_email", "CONTACT_EMAIL"),
            ("tool_consumer_instance_name", "PLATFORM_NAME"),
            ("tool_consumer_instance_description", "PLATFORM_DESCRIPTION"),
            ("tool_consumer_instance_url", "PLATFORM_URL"),
            ("tool_consumer_info_version", "PLATFORM_VERSION"),
            ("lis_person_name_given", "GIVEN_NAME"),
            ("lis_person_name_family", "FAMILY_NAME"),
            ("lis_person_name_full", "FULL_NAME"),
            ("lis_person_contact_email_primary", "EMAIL"),
            ("lis_person_sourcedid", "LIS_PERSON_SOURCEID"),
            ("context_id", "CONTEXT_ID"),
            ("context_title", "CONTEXT_TITLE"),
            ("lti_version", "LTI_VERSION"),
            ("lti_message_type", "LTI_MESSAGE_TYPE"),
            ("resource_link_id", "RESOURCE_LINK_ID"),
            ("resource_link_title", "RESOURCE_LINK_TITLE"),
            ("resource_link_description", "RESOURCE_LINK_DESCRIPTION"),
            ("org_defined_id", "ORG_DEFINED_ID"),
        ],
    )
    def test_v13_mappings(self, pyramid_request, lti_v13_params, lti_11_key, value):
        pyramid_request.lti_jwt = lti_v13_params

        assert LTIParams.from_request(pyramid_request)[lti_11_key] == value

    def test_v13_custom_fields(self, pyramid_request):
        pyramid_request.lti_jwt = {
            "https://purl.imsglobal.org/spec/lti/claim/custom": {"name": "value"}
        }

        assert LTIParams.from_request(pyramid_request)["custom_name"] == "value"

    def test_from_request_v11(self, pyramid_request):
        pyramid_request.POST = {"test": "key"}

        params = LTIParams.from_request(pyramid_request)

        assert params == params.v11 == pyramid_request.POST

    def test_from_request_v11_reads_only_the_body(self, pyramid_request):
        # A real request rather than Pyramid's dummy one, where GET, POST and
        # params are all the same dict.
        request = Request.blank(
            "/lti_launches?roles=Instructor&user_id=OTHER&not_in_the_body=1",
            POST={"roles": "Learner", "user_id": "USER_ID"},
        )
        request.lti_jwt = {}
        request.db = pyramid_request.db

        params = LTIParams.from_request(request)

        assert params == {"roles": "Learner", "user_id": "USER_ID"}

    def test_from_request_json(self, pyramid_request):
        pyramid_request.json_body = {"test": "key"}
        pyramid_request.content_type = "application/json"

        params = LTIParams.from_request(pyramid_request)

        assert params == params.v11 == pyramid_request.json_body

    def test_v13_when_empty(self):
        lti_params = LTIParams({})

        assert not lti_params.v13.get("ANY KEY")

    def test_it_doesnt_set_partial_keys(self, pyramid_request):
        pyramid_request.lti_jwt = {
            "https://purl.imsglobal.org/spec/lti/claim/custom": {
                "canvas_course_id": "SOME_ID"
            }
        }

        params = LTIParams.from_request(pyramid_request)

        # The existent params get returned
        assert params["custom_canvas_course_id"] == "SOME_ID"
        # Nonexistent ones in the same "level" are not present
        assert "custom_canvas_api_domain" not in params

    def test_prefers_lti1p1_ids(self, pyramid_request):
        pyramid_request.lti_jwt = {
            "sub": "v13",
            f"{CLAIM_PREFIX}/resource_link_id": {"id": "v13"},
            f"{CLAIM_PREFIX}/lti1p1": {
                "user_id": "user_id-v11",
                "resource_link_id": "resource_link_id-v11",
            },
        }

        params = LTIParams.from_request(pyramid_request)

        assert params["user_id"] == "user_id-v11"
        assert params["resource_link_id"] == "resource_link_id-v11"

    def test_serialize(self):
        lti_params = LTIParams(
            {
                "oauth_nonce": "STRIPPED",
                "oauth_timestamp": "STRIPPED",
                "oauth_signature": "STRIPPED",
                "auto_grading_config": "STRIPPED",
                "id_token": "STRIPPED",
                "other_values": "REMAIN",
            }
        )

        assert lti_params.serialize(extra="value") == {
            "other_values": "REMAIN",
            "extra": "value",
        }


class TestCanvasQuirks:
    @pytest.mark.parametrize(
        "target_link_uri,expected",
        (
            (
                "https://example.com/lti_launches?learner_canvas_user_id=1&resource_link_id=canvas_value",
                "canvas_value",
            ),
            (
                "https://example.com/lti_launches?resource_link_id=canvas_value",
                "standard_value",
            ),
            ("https://example.com/lti_launches", "standard_value"),
        ),
    )
    def test_from_request_reads_resource_link_id(
        self, pyramid_request, db_session, target_link_uri, expected
    ):
        factories.Assignment(
            resource_link_id="canvas_value",
            tool_consumer_instance_guid="GUID",
            course=factories.Course(lms_id="CONTEXT_ID"),
        )
        db_session.flush()
        pyramid_request.lti_jwt = {
            f"{CLAIM_PREFIX}/lti1p1": {"resource_link_id": "standard_value"},
            f"{CLAIM_PREFIX}/tool_platform": {"guid": "GUID"},
            f"{CLAIM_PREFIX}/context": {"id": "CONTEXT_ID"},
            TARGET_LINK_URI_CLAIM: target_link_uri,
        }
        # Neither is signed in LTI 1.3, they must not be used.
        pyramid_request.POST = {"resource_link_id": "DECOY"}
        pyramid_request.GET = {
            "resource_link_id": "DECOY",
            "learner_canvas_user_id": "DECOY",
        }

        lti_params = LTIParams.from_request(pyramid_request)

        assert lti_params["resource_link_id"] == expected

    @pytest.mark.parametrize(
        "speedgrader,expected",
        (("any_value", "canvas_value"), (None, "standard_value")),
    )
    def test_from_request_reads_resource_link_id_v11(
        self, pyramid_request, db_session, speedgrader, expected
    ):
        course = factories.Course(lms_id="CONTEXT_ID")
        factories.Assignment(
            resource_link_id="canvas_value",
            tool_consumer_instance_guid="GUID",
            course=course,
        )
        db_session.flush()
        pyramid_request.POST = {
            "resource_link_id": "standard_value",
            "tool_consumer_instance_guid": "GUID",
            "context_id": "CONTEXT_ID",
        }
        if speedgrader:
            pyramid_request.POST["learner_canvas_user_id"] = speedgrader
        pyramid_request.GET = {"resource_link_id": "canvas_value"}

        lti_params = LTIParams.from_request(pyramid_request)

        assert lti_params["resource_link_id"] == expected

    @pytest.mark.parametrize(
        "parameter_name,claim_name",
        [
            ("custom_canvas_course_id", "canvas_course_id"),
            ("custom_canvas_user_id", "canvas_user_id"),
        ],
    )
    def test_integer_canvas_parameters(
        self, pyramid_request, parameter_name, claim_name
    ):
        pyramid_request.lti_jwt = {f"{CLAIM_PREFIX}/custom": {claim_name: 1}}

        params = LTIParams.from_request(pyramid_request)

        assert isinstance(params[parameter_name], str)
        assert params[parameter_name] == "1"


class TestLaunchURLParams:
    def test_v11(self):
        request = Request.blank(
            "/lti_launches?url=FROM_QUERY&group_set=FROM_QUERY",
            POST={"url": "FROM_BODY"},
        )
        request.lti_jwt = {}

        assert launch_url_params(request) == {"url": "FROM_BODY"}

    def test_v13(self, pyramid_request):
        pyramid_request.lti_jwt = {
            TARGET_LINK_URI_CLAIM: "https://example.com/lti_launches?url=https%3A%2F%2Fexample.com%2Fdoc&group_set=1"
        }
        pyramid_request.GET = {"url": "FROM_QUERY", "focused_user": "FROM_QUERY"}
        pyramid_request.POST = {"url": "FROM_BODY", "focused_user": "FROM_BODY"}

        assert launch_url_params(pyramid_request) == {
            "url": "https://example.com/doc",
            "group_set": "1",
        }

    @pytest.mark.parametrize("target_link_uri", (None, 1, ""))
    def test_v13_without_target_link_uri(self, pyramid_request, target_link_uri):
        pyramid_request.lti_jwt = {
            "sub": "USER",
            TARGET_LINK_URI_CLAIM: target_link_uri,
        }
        pyramid_request.GET = pyramid_request.POST = {"url": "DECOY"}

        assert not launch_url_params(pyramid_request)

    def test_json_requests(self, pyramid_request):
        pyramid_request.content_type = "application/json"
        pyramid_request.GET = pyramid_request.POST = {"url": "DECOY"}

        assert not launch_url_params(pyramid_request)


class TestIncludeMe:
    def test_it_sets_lti_jwt(self, configurator):
        includeme(configurator)

        configurator.add_request_method.assert_called_once_with(
            LTIParams.from_request, name="lti_params", property=True, reify=True
        )

    @pytest.fixture
    def configurator(self):
        return create_autospec(Configurator, spec_set=True, instance=True)
