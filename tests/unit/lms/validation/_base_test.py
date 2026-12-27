import json
from unittest.mock import create_autospec, sentinel

import aiohttp
import pytest
from marshmallow import fields
from multidict import CIMultiDict, CIMultiDictProxy
from pyramid.httpexceptions import HTTPUnsupportedMediaType
from pyramid.testing import DummyRequest
from yarl import URL

from lms.services import ExternalAsyncRequestError, ExternalRequestError
from lms.validation._base import (
    JSONPyramidRequestSchema,
    PyramidRequestSchema,
    RequestsResponseSchema,
    ValidationError,
)
from tests import factories


class TestQueryAndFormLocation:
    class ExampleSchema(PyramidRequestSchema):
        location = "query_and_form"

        key = fields.Str(required=True)

    def test_it(self):
        data = {"key": "value"}

        request = DummyRequest(params=data)
        request.content_type = request.headers["content-type"] = "application/json"

        assert self.ExampleSchema(request).parse() == data

    def test_missing(self):
        request = DummyRequest(params={})
        request.content_type = request.headers["content-type"] = "application/json"

        with pytest.raises(ValidationError):
            assert self.ExampleSchema(request).parse()


class TestJSONPyramidRequestSchema:
    class ExampleSchema(JSONPyramidRequestSchema):
        key = fields.Str()

    def test_it_reads_from_json_content(self):
        data = {"key": "value"}

        request = DummyRequest(
            body=json.dumps(data),
            headers={"Content-Type": "application/json; charset=UTF-8"},
        )
        request.content_type = request.headers["content-type"] = "application/json"

        assert self.ExampleSchema(request).parse() == data

    @pytest.mark.parametrize("content_type", (None, "text/html"))
    def test_it_fails_without_json_content_type_header(self, content_type):
        request = DummyRequest(body=json.dumps({}))
        request.content_type = request.headers["content_type"] = content_type

        with pytest.raises(HTTPUnsupportedMediaType):
            self.ExampleSchema(request).parse()


class TestRequestsResponseSchema:
    class MySchema(RequestsResponseSchema):
        test_field = fields.Str(required=True)

    def test_it_returns_the_parsed_data_if_the_response_is_valid(self):
        response = factories.requests.Response(json_data={"test_field": "test_value"})
        schema = self.MySchema(response)

        parsed_data = schema.parse()

        assert parsed_data == {"test_field": "test_value"}

    @pytest.mark.parametrize(
        "response_body,validation_errors",
        [
            pytest.param(
                "{}",
                {"test_field": ["Missing data for required field."]},
                id="Valid JSON but doesn't match the schema",
            ),
            pytest.param(
                "foo",
                {"_schema": ["response doesn't have a valid JSON body"]},
                id="Not valid JSON at all",
            ),
        ],
    )
    def test_it_raises_ExternalRequestError_if_the_response_is_invalid(
        self, response_body, validation_errors
    ):
        response = factories.requests.Response(
            raw=response_body, request=sentinel.request
        )
        schema = self.MySchema(response)

        with pytest.raises(ExternalRequestError) as exc_info:
            schema.parse()

        exc = exc_info.value
        assert isinstance(exc, ExternalRequestError)
        assert exc.request == sentinel.request
        assert exc.response == response
        assert exc.validation_errors == validation_errors

    def test_it_returns_the_parsed_data_for_valid_aiohttp_response(self):
        response = create_autospec(aiohttp.ClientResponse, instance=True)
        response.sync_text = '{"test_field": "test_value"}'
        response.json = lambda: json.loads(response.sync_text)
        schema = self.MySchema(response)

        parsed_data = schema.parse()

        assert parsed_data == {"test_field": "test_value"}

    @pytest.mark.parametrize(
        "response_body,validation_errors",
        [
            pytest.param(
                "{}",
                {"test_field": ["Missing data for required field."]},
                id="Valid JSON but doesn't match the schema",
            ),
            pytest.param(
                "foo",
                {"_schema": ["response doesn't have a valid JSON body"]},
                id="Not valid JSON at all",
            ),
        ],
    )
    def test_it_raises_ExternalAsyncRequestError_for_invalid_aiohttp_response(
        self, response_body, validation_errors
    ):
        response = create_autospec(aiohttp.ClientResponse, instance=True)
        response.status = 403
        response.reason = "Forbidden"
        response.sync_text = response_body
        response.request_info = aiohttp.RequestInfo(
            url=URL("https://example.com/resource"),
            method="GET",
            headers=CIMultiDictProxy(CIMultiDict()),
            real_url=URL("https://example.com/resource"),
        )
        response.json = lambda: json.loads(response.sync_text)
        schema = self.MySchema(response)

        with pytest.raises(ExternalAsyncRequestError) as exc_info:
            schema.parse()

        exc = exc_info.value
        assert isinstance(exc, ExternalRequestError)
        assert exc.response == response
        assert exc.status_code == 403
        assert exc.reason == "Forbidden"
        assert exc.method == "GET"
        assert exc.url == "https://example.com/resource"
        assert exc.response_body == response_body
        assert exc.validation_errors == validation_errors

    def test_it_raises_ExternalRequestError_if_response_is_None(self):
        schema = self.MySchema(None)

        with pytest.raises(ExternalRequestError) as exc_info:
            schema.parse()

        exc = exc_info.value
        assert exc.request is None
        assert exc.response is None
        assert exc.validation_errors == {
            "_schema": ["response doesn't have a valid JSON body"]
        }
