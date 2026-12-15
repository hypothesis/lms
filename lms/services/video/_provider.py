"""The contract every video repository implements.

A video provider is a source of videos that an assignment can point at:
Panopto, and later Kaltura and Vimeo. Each one authenticates differently and
speaks its own API, but the launch view, the file picker and `document_uri`
only need the handful of things below, so they go through this protocol
instead of naming a provider.

See `lms.services.video._registry` for how a provider is looked up.
"""

from dataclasses import dataclass
from typing import Literal, NotRequired, Protocol, TypedDict

from lms.js_config_types import APICallInfo
from lms.services.exceptions import SerializableError


class VideoFile(TypedDict):
    """A video or folder in a provider's library, as shown in the file picker.

    This is the shape `LMSFilePicker` expects. `id` is the document URL that
    gets stored with the assignment for a video, and an opaque folder id for a
    folder.
    """

    type: Literal["File", "Folder"]
    mime_type: NotRequired[Literal["video"]]

    id: str
    display_name: str

    duration: NotRequired[float]
    """Duration of the video in seconds."""

    updated_at: NotRequired[str]
    """When the video was created. Omitted by providers that don't report it."""

    thumbnail_url: NotRequired[str]

    contents: NotRequired[APICallInfo]
    """API call to use to fetch the contents of a folder."""


@dataclass(frozen=True)
class VideoPlayback:
    """How Via should play a video.

    Providers differ in what they can give us. Canvas Studio hands over a URL
    that a `<video>` element can load; Panopto only supports playback through
    its own iframe embed. `player` names the Via player component that knows
    how to handle `url`, and Via loads it without learning which provider the
    video came from.
    """

    player: Literal["html-video", "panopto"]
    url: str


class VideoUnavailableError(SerializableError):
    """A video can't be played, so the assignment can't be launched."""

    def __init__(self, scheme: str, message: str):
        super().__init__(error_code=f"{scheme}_video_unavailable", message=message)


class VideoProvider(Protocol):
    """A source of videos that assignments can be created from."""

    scheme: str
    """URL scheme of this provider's document URLs."""

    @staticmethod
    def enabled_for(application_instance) -> bool:
        """Return whether this provider is configured for an install."""
        ...

    def list_media(self, folder_id: str | None = None) -> list[VideoFile]:
        """List the folders and videos the current user can choose from.

        `folder_id` is None for the top level of the library.
        """
        ...

    def media_id_from_url(self, url: str) -> str | None:
        """Return the provider's media id for a `<scheme>://media/<id>` URL.

        Returns None if the URL doesn't belong to this provider.
        """
        ...

    def canonical_url(self, media_id: str) -> str:
        """Return the stable URL that annotations on this video are saved against.

        This must not change between launches, or annotations made before the
        change become invisible, so it can't be a signed or expiring URL.
        """
        ...

    def playback(self, media_id: str) -> VideoPlayback | None:
        """Return how Via should play this video, or None if it can't be played."""
        ...

    def transcript_url(self, media_id: str) -> str | None:
        """Return the provider's transcript URL, or None if there is no transcript.

        The URL may need this provider's credentials to fetch, so it is not
        handed to Via directly: `fetch_transcript` is what actually reads it.
        Callers use this to find out *whether* a transcript exists, which is
        what decides between a normal launch and a no-transcript one.
        """
        ...

    def fetch_transcript(self, media_id: str) -> str | None:
        """Return the transcript's contents in WebVTT or SRT format.

        Those are the two formats Via's transcript endpoint parses. A provider
        whose API returns anything else converts it here.
        """
        ...
