"""What plays on a station, from the public program service of the ARD."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from music_assistant_models.streamdetails import StreamMetadata

NOW_PLAYING_URL: Final[str] = "https://programm-api.ard.de/radio/api/now"
# Several players on the same station share one answer.
NOW_PLAYING_CACHE_SECONDS: Final[int] = 10

MIN_UPDATE_INTERVAL: Final[int] = 10
# An item can end earlier than announced, so ask again after this at the latest.
MAX_UPDATE_INTERVAL: Final[int] = 60
UPDATE_AFTER_CHANGE_SECONDS: Final[int] = 2

_MUSIC_CLIP_TYPE: Final[str] = "music"


@dataclass(frozen=True)
class OnAir:
    """The song, the report or the program a station has on air."""

    # identifies the item, so a change of it can be told apart from a repeat
    key: str
    is_song: bool
    title: str
    artist: str | None
    description: str | None
    end: datetime | None

    def metadata(self, image_url: str) -> StreamMetadata:
        """
        Return the metadata to show for the item.

        :param image_url: The picture to show with it.
        """
        return StreamMetadata(
            title=self.title,
            artist=self.artist,
            description=self.description,
            image_url=image_url,
        )


def parse_on_air(answer: Any, livestream_id: str, now: datetime) -> OnAir | None:
    """
    Return what a station has on air: a song or a report over the program around it.

    :param answer: The JSON answer of the service.
    :param livestream_id: The id of the live stream of the station.
    :param now: The current time, with a time zone.
    """
    entry = _find_entry(answer, livestream_id)
    if entry is None:
        return None
    program = _text(entry.get("title"))
    clip = entry.get("clip")
    if isinstance(clip, dict) and (title := _text(clip.get("title"))):
        start, end = _parse_time(clip.get("start")), _parse_time(clip.get("end"))
        # without an end, a clip would stay on display through the talk after it
        if start is not None and end is not None and start <= now < end:
            is_song = clip.get("type") == _MUSIC_CLIP_TYPE
            return OnAir(
                key=f"clip|{clip.get('start')}|{title}",
                is_song=is_song,
                title=title,
                # for a report the service names its author, the program says more
                artist=_text(clip.get("artist")) if is_song else program,
                description=program,
                end=end,
            )
    if not program:
        return None
    return OnAir(
        key=f"program|{entry.get('start')}|{program}",
        is_song=False,
        title=program,
        artist=None,
        description=_text(entry.get("subTitle")),
        end=_parse_time(entry.get("end")),
    )


def next_update_interval(on_air: OnAir | None, now: datetime) -> int:
    """
    Return the number of seconds until the station should be asked again.

    :param on_air: What the station has on air now.
    :param now: The current time, with a time zone.
    """
    if on_air is None or on_air.end is None:
        return MAX_UPDATE_INTERVAL
    seconds = int((on_air.end - now).total_seconds()) + UPDATE_AFTER_CHANGE_SECONDS
    return max(MIN_UPDATE_INTERVAL, min(MAX_UPDATE_INTERVAL, seconds))


def _find_entry(answer: Any, livestream_id: str) -> dict[str, Any] | None:
    """Return the entry of a live stream in an answer of the service."""
    if not isinstance(answer, list):
        return None
    for entry in answer:
        if isinstance(entry, dict) and entry.get("livestreamId") == livestream_id:
            return entry
    return None


def _parse_time(value: Any) -> datetime | None:
    """Return a time of the service, or None when it is missing or unreadable."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _text(value: Any) -> str | None:
    """Return a text without surrounding white space, or None when it is empty."""
    if not isinstance(value, str):
        return None
    return value.strip() or None
