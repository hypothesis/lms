import json
import time
from datetime import datetime
from urllib.parse import urlencode

import oauthlib.common
import oauthlib.oauth1
import pytest
from h_matchers import Any

from lms.models import Assignment, AutoGradingConfig, User
from lms.resources._js_config import JSConfig


class TestBasicLTILaunch:
    def test_requests_with_no_oauth_signature_are_forbidden(
        self, lti_params, do_lti_launch
    ):
        del lti_params["oauth_signature"]

        response = do_lti_launch(post_params=lti_params, status=403)

        assert response.headers["Content-Type"] == Any.string.matching("^text/html")
        assert response.html

    def test_replayed_requests_are_forbidden(self, lti_params, do_lti_launch):
        do_lti_launch(post_params=lti_params, status=200)

        do_lti_launch(post_params=lti_params, status=403)

    def test_unconfigured_basic_lti_launch(
        self, lti_params, do_lti_launch, get_client_config
    ):
        response = do_lti_launch(
            post_params=lti_params,
            status=200,
        )

        assert get_client_config(response)["mode"] == JSConfig.Mode.FILE_PICKER

    def test_db_configured_basic_lti_launch(
        self, lti_params, assignment, do_lti_launch, get_client_config
    ):
        response = do_lti_launch(post_params=lti_params, status=200)

        js_config = get_client_config(response)
        assert js_config["mode"] == JSConfig.Mode.BASIC_LTI_LAUNCH
        assert urlencode({"url": assignment.document_url}) in js_config["viaUrl"]

    def test_basic_lti_launch_canvas_deep_linking_url(
        self, do_lti_launch, url_launch_params, db_session, get_client_config
    ):
        get_params, post_params = url_launch_params

        response = do_lti_launch(
            get_params=get_params, post_params=post_params, status=200
        )

        js_config = get_client_config(response)
        assert js_config["mode"] == JSConfig.Mode.BASIC_LTI_LAUNCH
        assert (
            urlencode({"url": "https://url-configured.com/document.pdf"})
            in js_config["viaUrl"]
        )
        assert (
            db_session.query(Assignment)
            .filter_by(document_url="https://url-configured.com/document.pdf")
            .count()
            == 1
        )

    def test_basic_lti_launch_ignores_lti_params_in_the_query_string(
        self, do_lti_launch, db_session, lti_params, sign_lti_params, assignment
    ):
        post_params = sign_lti_params(dict(lti_params, roles="Learner"))

        do_lti_launch(
            get_params={
                "roles": "Instructor",
                "user_id": "OTHER",
                "lis_person_contact_email_primary": "other@example.com",
                "lis_person_name_full": "Other",
                "context_id": "OTHER",
                "url": "https://example.com/other.pdf",
            },
            post_params=post_params,
            status=200,
        )

        user = db_session.query(User).one()
        assert user.user_id == lti_params["user_id"]
        assert user.roles == "Learner"
        assert user.email == lti_params["lis_person_contact_email_primary"]
        assert user.display_name == lti_params["lis_person_name_full"]
        db_session.refresh(assignment)
        assert assignment.document_url == "http://db-configured.com/document.pdf"
        assert assignment.course.lms_id == lti_params["context_id"]

    def test_basic_lti_launch_canvas_ignores_configuration_in_the_query_string(
        self, do_lti_launch, db_session, url_launch_params
    ):
        _, post_params = url_launch_params

        do_lti_launch(
            get_params={
                "url": "https://example.com/other.pdf",
                "auto_grading_config": json.dumps(
                    {
                        "grading_type": "all_or_nothing",
                        "activity_calculation": "separate",
                        "required_annotations": 1,
                    }
                ),
            },
            post_params=post_params,
            status=200,
        )

        assignment = db_session.query(Assignment).one()
        assert assignment.document_url == "https://url-configured.com/document.pdf"
        assert not db_session.query(AutoGradingConfig).count()

    def test_basic_lti_launch_canvas_deep_linking_canvas_file(
        self, do_lti_launch, db_session, canvas_file_launch_params, get_client_config
    ):
        get_params, post_params = canvas_file_launch_params

        response = do_lti_launch(
            get_params=get_params, post_params=post_params, status=200
        )

        js_config = get_client_config(response)
        assert js_config["mode"] == JSConfig.Mode.BASIC_LTI_LAUNCH
        assert (
            js_config["api"]["viaUrl"]["path"]
            == "/api/canvas/assignments/rli-1234/via_url"
        )
        assert (
            db_session.query(Assignment)
            .filter_by(document_url="canvas://file/course/1/file_id/2")
            .count()
            == 1
        )

    def test_basic_lti_launch_persists_due_date(
        self, do_lti_launch, db_session, lti_params, sign_lti_params
    ):
        post_params = sign_lti_params(
            dict(
                lti_params,
                url="https://due-date.com/document.pdf",
                due_date="2026-07-01T12:00:00+00:00",
                tool_consumer_info_product_family_code="canvas",
            )
        )

        do_lti_launch(post_params=post_params, status=200)

        assignment = (
            db_session.query(Assignment)
            .filter_by(document_url="https://due-date.com/document.pdf")
            .one()
        )
        assert assignment.due_date == datetime(2026, 7, 1, 12, 0, 0)  # noqa: DTZ001

    def test_basic_lti_launch_persists_one_auto_grading_config_per_phase(
        self, do_lti_launch, db_session, lti_params, sign_lti_params
    ):
        post_params = sign_lti_params(
            dict(
                lti_params,
                url="https://auto-grading.com/document.pdf",
                auto_grading_config=json.dumps(
                    {
                        "activity_calculation": "cumulative",
                        "grading_type": "scaled",
                        "required_annotations": 3,
                        "required_replies": 1,
                    }
                ),
                tool_consumer_info_product_family_code="canvas",
            )
        )

        do_lti_launch(post_params=post_params, status=200)

        assignment = (
            db_session.query(Assignment)
            .filter_by(document_url="https://auto-grading.com/document.pdf")
            .one()
        )
        # A launch carrying one config stores one phase, chained to nothing.
        assert assignment.auto_grading_config.required_annotations == 3
        assert assignment.auto_grading_config.previous_config_id is None
        assert db_session.query(AutoGradingConfig).count() == 1

    def test_basic_lti_launch_persists_a_config_chain_for_paced_grades(
        self, do_lti_launch, db_session, lti_params, sign_lti_params
    ):
        post_params = sign_lti_params(
            dict(
                lti_params,
                url="https://paced-grades.com/document.pdf",
                auto_grading_config=json.dumps(
                    [
                        {
                            "activity_calculation": "cumulative",
                            "grading_type": "scaled",
                            "required_annotations": 2,
                        },
                        {
                            "activity_calculation": "cumulative",
                            "grading_type": "scaled",
                            "required_annotations": 5,
                        },
                    ]
                ),
                tool_consumer_info_product_family_code="canvas",
            )
        )

        # Launched twice on purpose. The second launch reads the stored chain
        # back and writes it out again, which is where a read that only follows
        # the head would drop every phase after the first: the surplus is
        # deleted rather than relinked.
        do_lti_launch(post_params=post_params, status=200)
        # A launch of its own, the LMS never sends the same nonce twice.
        do_lti_launch(
            post_params=sign_lti_params(dict(post_params, oauth_nonce="SECOND_NONCE")),
            status=200,
        )

        assignment = (
            db_session.query(Assignment)
            .filter_by(document_url="https://paced-grades.com/document.pdf")
            .one()
        )
        # `Assignment.auto_grading_config` points at the first phase; the ones
        # after it follow by `previous_config_id`, in grading-phase order.
        first_phase = assignment.auto_grading_config
        second_phase = (
            db_session.query(AutoGradingConfig)
            .filter_by(previous_config_id=first_phase.id)
            .one()
        )

        assert first_phase.previous_config_id is None
        assert first_phase.required_annotations == 2
        assert second_phase.required_annotations == 5
        # Relaunching reuses the rows rather than appending to the chain.
        assert db_session.query(AutoGradingConfig).count() == 2

    @pytest.fixture
    def assignment(self, db_session, application_instance, lti_params):
        assignment = Assignment(
            resource_link_id=lti_params["resource_link_id"],
            tool_consumer_instance_guid=application_instance.tool_consumer_instance_guid,
            document_url="http://db-configured.com/document.pdf",
        )

        db_session.add(assignment)
        db_session.commit()

        return assignment

    @pytest.fixture
    def lti_params(self, application_instance, sign_lti_params):
        params = {
            "context_id": "con-182",
            "context_label": "SI182",
            "context_title": "Design of Personal Environments",
            "context_type": "CourseSection",
            "custom_context_memberships_url": "https://apps.imsglobal.org/lti/cert/tp/tp_membership.php/context/con-182/membership?b64=a2puNjk3b3E5YTQ3Z28wZDRnbW5xYzZyYjU%3D",
            "custom_context_setting_url": "https://apps.imsglobal.org/lti/cert/tp/tp_settings.php/lis/CourseSection/con-182/bindings/ims/cert/custom?b64=a2puNjk3b3E5YTQ3Z28wZDRnbW5xYzZyYjU%3D",
            "custom_link_setting_url": "$LtiLink.custom.url",
            "custom_system_setting_url": "https://apps.imsglobal.org/lti/cert/tp/tp_settings.php/ToolProxy/Hypothesis1b40eafba184a131307049e01e9c147d/custom?b64=a2puNjk3b3E5YTQ3Z28wZDRnbW5xYzZyYjU%3D",
            "custom_tc_profile_url": "https://apps.imsglobal.org/lti/cert/tp/tp_tcprofile.php?b64=a2puNjk3b3E5YTQ3Z28wZDRnbW5xYzZyYjU%3D",
            "launch_presentation_document_target": "iframe",
            "launch_presentation_locale": "en_US",
            "launch_presentation_return_url": "https://apps.imsglobal.org/lti/cert/tp/tp_return.php/basic-lti-launch-request",
            "lis_course_section_sourcedid": "id-182",
            "lis_person_contact_email_primary": "jane@school.edu",
            "lis_person_name_family": "Lastname",
            "lis_person_name_full": "Jane Q. Lastname",
            "lis_person_name_given": "Jane",
            "lis_person_sourcedid": "school.edu:jane",
            "lti_message_type": "basic-lti-launch-request",
            "lti_version": "LTI-1p0",
            "oauth_callback": "about:blank",
            "oauth_consumer_key": application_instance.consumer_key,
            "oauth_nonce": "38d6db30e395417659d068164ca95169",
            "oauth_signature_method": "HMAC-SHA1",
            "oauth_timestamp": str(int(time.time())),
            "oauth_version": "1.0",
            "resource_link_id": "rli-1234",
            "resource_link_title": "Link 1234",
            "resourcelinkid": "rli-1234",
            "roles": "Instructor",
            "tool_consumer_info_product_family_code": "imsglc",
            "tool_consumer_info_version": "1.1",
            "tool_consumer_instance_description": "IMS Testing Description",
            "tool_consumer_instance_guid": application_instance.tool_consumer_instance_guid,
            "tool_consumer_instance_name": "IMS Testing Instance",
            "user_id": "123456",
        }

        return sign_lti_params(params)

    @pytest.fixture
    def canvas_file_launch_params(self, lti_params, sign_lti_params):
        # Like Canvas does: the query params of the launch URL are also in the
        # body, which is what gets signed.
        get_params = {"canvas_file": "true", "file_id": "2"}

        return get_params, sign_lti_params(
            dict(
                lti_params,
                **get_params,
                custom_canvas_course_id="1",
                tool_consumer_info_product_family_code="canvas",
            )
        )

    @pytest.fixture
    def url_launch_params(self, lti_params, sign_lti_params):
        return {}, sign_lti_params(
            dict(
                lti_params,
                url="https://url-configured.com/document.pdf",
                tool_consumer_info_product_family_code="canvas",
            )
        )

    @pytest.fixture
    def sign_lti_params(self, oauth_client):
        def _sign(params):
            params["oauth_signature"] = oauth_client.get_oauth_signature(
                oauthlib.common.Request(
                    "http://localhost/lti_launches", "POST", body=params
                )
            )
            return params

        return _sign
