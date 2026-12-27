from unittest.mock import Mock, create_autospec, sentinel

import pytest

from lms.models import Course
from lms.product.plugin.course_copy import CourseCopyFilesHelper, CourseCopyGroupsHelper
from lms.services.exceptions import (
    ExternalAsyncRequestError,
    ExternalRequestError,
    OAuth2TokenError,
)
from tests import factories


class TestCourseCopyFilesHelper:
    @pytest.mark.parametrize(
        "file,expected",
        [
            (factories.File.build(), True),
            (None, False),
        ],
    )
    def test_is_file_in_course(self, file_service, helper, file, expected):
        file_service.get.return_value = file

        is_in_course = helper.is_file_in_course(
            sentinel.course_id, sentinel.file_id, sentinel.type
        )

        file_service.get.assert_called_once_with(
            sentinel.file_id, sentinel.type, sentinel.course_id
        )
        assert is_in_course == expected

    @pytest.mark.parametrize(
        "exception", [None, ExternalRequestError, ExternalAsyncRequestError]
    )
    def test_find_matching_file_in_course(
        self, helper, file_service, exception, store_new_course_files
    ):
        if exception:
            store_new_course_files.side_effect = exception

        file_service.get.return_value = factories.File()
        file_service.find_copied_file.return_value = factories.File()

        new_file = helper.find_matching_file_in_course(
            store_new_course_files,
            sentinel.file_type,
            sentinel.original_file_id,
            sentinel.new_course_id,
        )

        store_new_course_files.assert_called_once_with(sentinel.new_course_id)
        file_service.get.assert_called_once_with(
            sentinel.original_file_id, type_=sentinel.file_type
        )
        file_service.find_copied_file.assert_called_once_with(
            sentinel.new_course_id, file_service.get.return_value
        )

        assert new_file

    def test_find_matching_file_raises_OAuth2TokenError(
        self, helper, store_new_course_files
    ):
        store_new_course_files.side_effect = OAuth2TokenError

        with pytest.raises(OAuth2TokenError):
            helper.find_matching_file_in_course(
                store_new_course_files,
                sentinel.file_type,
                sentinel.original_file_id,
                sentinel.new_course_id,
            )

    def test_find_matching_file_in_course_no_existing_file(self, helper, file_service):
        store_new_course_files = Mock()
        file_service.get.return_value = factories.File()
        file_service.find_copied_file.return_value = None

        assert not helper.find_matching_file_in_course(
            store_new_course_files,
            sentinel.file_type,
            sentinel.original_file_id,
            sentinel.new_course_id,
        )

        store_new_course_files.assert_called_once_with(sentinel.new_course_id)
        file_service.get.assert_called_once_with(
            sentinel.original_file_id, type_=sentinel.file_type
        )
        file_service.find_copied_file.assert_called_once_with(
            sentinel.new_course_id, file_service.get.return_value
        )

    def test_find_matching_file_in_course_no_copied_file(self, helper, file_service):
        store_new_course_files = Mock()
        file_service.get.return_value = None

        assert not helper.find_matching_file_in_course(
            store_new_course_files,
            sentinel.file_type,
            sentinel.original_file_id,
            sentinel.new_course_id,
        )

        store_new_course_files.assert_called_once_with(sentinel.new_course_id)
        file_service.get.assert_called_once_with(
            sentinel.original_file_id, type_=sentinel.file_type
        )

    @pytest.mark.usefixtures("file_service")
    def test_factory(self, pyramid_request):
        plugin = CourseCopyFilesHelper.factory(sentinel.context, pyramid_request)

        assert isinstance(plugin, CourseCopyFilesHelper)

    @pytest.fixture
    def helper(self, file_service):
        return CourseCopyFilesHelper(file_service=file_service)

    @pytest.fixture
    def store_new_course_files(self):
        return create_autospec(lambda _: None)  # pragma: nocover


class TestCourseCopyGroupsHelper:
    @pytest.mark.parametrize("raising", [True, False])
    def test_find_matching_group_in_course(
        self, helper, grouping_plugin, raising, course, group_set_service
    ):
        if raising:
            grouping_plugin.get_group_sets.side_effect = ExternalRequestError

        new_group_set_id = helper.find_matching_group_set_in_course(
            course, sentinel.group_set_id
        )

        grouping_plugin.get_group_sets.assert_called_once_with(course)
        group_set_service.find_group_set.assert_any_call(
            course.application_instance, lms_id=sentinel.group_set_id
        )
        group_set_service.find_group_set.assert_called_with(
            application_instance=course.application_instance,
            name=group_set_service.find_group_set.return_value.name,
            context_id=course.lms_id,
        )
        course.set_mapped_group_set_id(
            sentinel.group_set_id, group_set_service.find_group_set.return_value.lms_id
        )
        assert new_group_set_id == group_set_service.find_group_set.return_value.lms_id

    def test_find_matching_file_raises_OAuth2TokenError(self, helper, grouping_plugin):
        grouping_plugin.get_group_sets.side_effect = OAuth2TokenError

        with pytest.raises(OAuth2TokenError):
            helper.find_matching_group_set_in_course(
                sentinel.course, sentinel.group_set_id
            )

    def test_find_matching_group_in_course_no_stored_group_from_original_course(
        self, helper, grouping_plugin, course, group_set_service
    ):
        group_set_service.find_group_set.return_value = None

        new_group_set_id = helper.find_matching_group_set_in_course(
            course, sentinel.group_set_id
        )

        grouping_plugin.get_group_sets.assert_called_once_with(course)
        group_set_service.find_group_set.assert_any_call(
            course.application_instance, lms_id=sentinel.group_set_id
        )
        assert not new_group_set_id

    def test_find_matching_group_in_course_no_stored_group_from_new_course(
        self, helper, grouping_plugin, group_set_service, course
    ):
        group_set_service.find_group_set.side_effect = [
            group_set_service.find_group_set.return_value,
            None,
        ]

        new_group_set_id = helper.find_matching_group_set_in_course(
            course, sentinel.group_set_id
        )

        grouping_plugin.get_group_sets.assert_called_once_with(course)
        group_set_service.find_group_set.assert_any_call(
            course.application_instance, lms_id=sentinel.group_set_id
        )
        group_set_service.find_group_set.assert_called_with(
            application_instance=course.application_instance,
            name=group_set_service.find_group_set.return_value.name,
            context_id=course.lms_id,
        )
        assert not new_group_set_id

    @pytest.mark.usefixtures("course_service", "grouping_plugin", "group_set_service")
    def test_factory(self, pyramid_request):
        plugin = CourseCopyGroupsHelper.factory(sentinel.context, pyramid_request)

        assert isinstance(plugin, CourseCopyGroupsHelper)

    @pytest.fixture
    def course(self):
        # Using a mock instead of a factory here, we don't care about the
        # date course holds, just its methods.
        return create_autospec(Course, spec_set=True, instance=True)

    @pytest.fixture
    def helper(self, group_set_service, grouping_plugin):
        return CourseCopyGroupsHelper(group_set_service, grouping_plugin)
