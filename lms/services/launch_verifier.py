"""LTI launch request verifier service."""

from datetime import datetime, timedelta

from oauthlib.oauth1 import RequestValidator, SignatureOnlyEndpoint
from sqlalchemy.dialects.postgresql import insert

from lms.models import TaskDone
from lms.services.application_instance import ApplicationInstanceNotFound


class LTILaunchVerificationError(Exception):
    """
    Raised when LTI launch request verification fails.

    This is the base class for all LTI launch request verification errors.
    Different subclasses of this exception class are raised for specific
    failure types.
    """


class ConsumerKeyLaunchVerificationError(LTILaunchVerificationError):
    """Raised when the request's consumer_key doesn't exist in the DB."""


class LTIOAuthError(LTILaunchVerificationError):
    """Raised when OAuth signature verification of a launch request fails."""


class LaunchVerifier:
    """LTI launch request verifier."""

    def __init__(self, _context, request):
        self._request = request

        self._oauth1_endpoint = SignatureOnlyEndpoint(
            _OAuthRequestValidator(
                application_instance_service=self._request.find_service(
                    name="application_instance"
                )
            )
        )

        self._request_verified = False
        self._exception = None

    def verify(self):
        """
        Raise if the current request isn't a valid LTI launch request.

        :raise LTILaunchVerificationError: if the request isn't a valid LTI
          launch request. Different :exc:`LTILaunchVerificationError`
          subclasses are raised for different types of verification failure.

        :raise NoConsumerKey: If the request has no oauth_consumer_key
          parameter (maybe it's not an LTI launch request at all?)

        :raise ConsumerKeyLaunchVerificationError: If the request's
          oauth_consumer_key parameter isn't found in our database (this
          appears to be an invalid LTI launch request).

        :raise LTIOAuthError: If OAuth 1.0 verification of the request and its
          signature fails
        """
        if not self._request_verified:
            try:
                self._verify()
            except LTILaunchVerificationError as err:
                self._exception = err
            finally:
                self._request_verified = True

        if self._exception:
            raise self._exception

    def _verify(self):
        # As part of our parsing, LTI11AuthSchema has been applied to
        # the request before we get this far. This means that all of the
        # results are in `params` but they might have come from either the body
        # or GET params. `oauthlib` cares a great deal about where things
        # should come from, so we need to put them back in the right place.

        method = self._request.method
        if method != "POST":
            raise LTIOAuthError("LTI launches should use POST")  # noqa: EM101, TRY003

        is_valid, oauth_request = self._oauth1_endpoint.validate_request(
            # The docs for `validate_request` say to send the full URL with
            # params, but here we don't. I think LTI tool consumers sign
            # without any params, but some times add some (looking at you
            # Canvas)
            uri=self._request.path_url,
            http_method=method,
            body=self._request.body,
            headers=self._request.headers,
        )

        if not is_valid:
            raise LTIOAuthError("OAuth signature is not valid")  # noqa: EM101, TRY003

        if not self._is_new_nonce(oauth_request):
            raise LTIOAuthError("OAuth nonce has already been used")  # noqa: EM101, TRY003

    def _is_new_nonce(self, oauth_request) -> bool:
        """Record the request's nonce, return False if it was already used."""
        key = (
            f"lti_11_nonce::{oauth_request.client_key}"
            f"::{oauth_request.timestamp}::{oauth_request.nonce}"
        )
        # Past this point the timestamp is too old to be accepted anyway.
        expires_at = datetime.utcfromtimestamp(  # noqa: DTZ004
            int(oauth_request.timestamp)
        ) + timedelta(seconds=_OAuthRequestValidator.timestamp_lifetime)

        inserted = self._request.db.execute(
            insert(TaskDone)
            .values(key=key, expires_at=expires_at)
            .on_conflict_do_nothing(index_elements=["key"])
            .returning(TaskDone.id)
        )
        return inserted.first() is not None


class _OAuthRequestValidator(RequestValidator):
    # Value lifted from `oauth2` which is an `oauth1` library as was used by
    # PyLTI. The default in `oauthlib` is 600
    timestamp_lifetime = 300  # In seconds, five minutes.

    # Tell oauthlib we are chill about http for local testing
    enforce_ssl = False

    def __init__(self, application_instance_service):
        super().__init__()

        self.application_instance_service = application_instance_service

    def check_client_key(self, client_key):  # noqa: ARG002
        """Check that the client key only contains safe characters."""

        return True

    def check_nonce(self, nonce):  # noqa: ARG002
        """Check that the nonce only contains only safe characters."""

        return True

    def validate_timestamp_and_nonce(  # noqa: PLR0913
        # Not our design, we have to fit in with this API
        self,
        client_key,  # noqa: ARG002
        timestamp,  # noqa: ARG002
        nonce,  # noqa: ARG002
        request,  # noqa: ARG002
        request_token=None,  # noqa: ARG002
        access_token=None,  # noqa: ARG002
    ):
        """Validate that the nonce has not been used before."""

        # oauthlib calls this before it checks the signature. Nonces are
        # checked in `LaunchVerifier` instead, once the signature is known to
        # be valid, so only genuine launches get to write to the DB.
        return True

    def validate_client_key(self, client_key, request):  # noqa: ARG002
        """Validate that supplied client key is registered and valid."""

        # This is slightly incorrect, but we are just going to say the client
        # key is fine! Even though this might not be true. This is because
        # we would have to look up the DB to find out, and we _have_ to do
        # that in the next step `get_client_secret()`

        return True

    def get_client_secret(self, client_key, request):  # noqa: ARG002
        """Retrieve the client secret associated with the client key."""

        try:
            return self.application_instance_service.get_by_consumer_key(
                client_key
            ).shared_secret
        except ApplicationInstanceNotFound as err:
            raise ConsumerKeyLaunchVerificationError from err
