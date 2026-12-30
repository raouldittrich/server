"""Test what the Deutschlandradio provider shows as playing on a station."""

from datetime import datetime, timedelta
from typing import Any

import pytest

from music_assistant.providers.deutschlandradio.now_playing import (
    MAX_UPDATE_INTERVAL,
    MIN_UPDATE_INTERVAL,
    next_update_interval,
    parse_on_air,
)

STREAM_ID = "urn:ard:permanent-livestream:852d5b4d3a03126f"
NOW = datetime.fromisoformat("2026-12-30T15:23:30+0100")


def _answer(clip: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return an answer of the program service with the given clip."""
    entry: dict[str, Any] = {
        "livestreamId": STREAM_ID,
        "title": "Tonart",
        "subTitle": "Das Musikmagazin am Nachmittag",
        "start": "2026-12-30T15:05:00+0100",
        "end": "2026-12-30T17:00:00+0100",
    }
    if clip:
        entry["clip"] = clip
    return [{"livestreamId": "other"}, entry]


def _clip(kind: str, end: str | None = "2026-12-30T15:25:30+0100") -> dict[str, Any]:
    """Return a clip that is on air at NOW."""
    return {
        "type": kind,
        "title": "Some kind of high",
        "artist": "NEIKED",
        "start": "2026-12-30T15:23:01+0100",
        "end": end,
    }


def test_song_shows_with_its_artist() -> None:
    """A song shows over the program around it."""
    on_air = parse_on_air(_answer(_clip("music")), STREAM_ID, NOW)
    assert on_air is not None
    assert on_air.is_song
    assert (on_air.title, on_air.artist) == ("Some kind of high", "NEIKED")


def test_report_shows_with_its_program() -> None:
    """A spoken report shows with the name of the program."""
    on_air = parse_on_air(_answer(_clip("audio")), STREAM_ID, NOW)
    assert on_air is not None
    assert not on_air.is_song
    assert on_air.artist == "Tonart"


@pytest.mark.parametrize("clip", [None, _clip("music", None), _clip("music", NOW.isoformat())])
def test_program_shows_without_a_current_clip(clip: dict[str, Any] | None) -> None:
    """The program shows when no clip is known, or it ended, or its end is unknown."""
    on_air = parse_on_air(_answer(clip), STREAM_ID, NOW)
    assert on_air is not None
    assert on_air.title == "Tonart"
    assert on_air.description == "Das Musikmagazin am Nachmittag"


@pytest.mark.parametrize("answer", [None, {}, [], ["x"], [{"livestreamId": "other"}]])
def test_unknown_station_or_broken_answer(answer: Any) -> None:
    """An answer without the station shows nothing."""
    assert parse_on_air(answer, STREAM_ID, NOW) is None


def test_update_interval_follows_the_end_of_the_item() -> None:
    """The next question comes shortly after the item ends, within the limits."""
    on_air = parse_on_air(_answer(_clip("music")), STREAM_ID, NOW)
    assert on_air is not None
    assert on_air.end is not None
    assert next_update_interval(on_air, on_air.end - timedelta(seconds=30)) == 32
    assert next_update_interval(on_air, on_air.end) == MIN_UPDATE_INTERVAL
    assert next_update_interval(on_air, NOW) == MAX_UPDATE_INTERVAL
    assert next_update_interval(None, NOW) == MAX_UPDATE_INTERVAL
