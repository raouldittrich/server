"""Test the Deutschlandradio provider in a running server, with recorded-style answers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest
from music_assistant_models.enums import ContentType, MediaType
from music_assistant_models.errors import MediaNotFoundError, UnplayableMediaError
from music_assistant_models.media_items import BrowseFolder, Podcast, Radio
from music_assistant_models.streamdetails import StreamMetadata

from music_assistant.helpers.datetime import utc
from music_assistant.mass import MusicAssistant
from music_assistant.providers.deutschlandradio.constants import STATIONS
from music_assistant.providers.deutschlandradio.now_playing import MAX_UPDATE_INTERVAL
from music_assistant.providers.deutschlandradio.provider import DeutschlandradioProvider

FEED_URL = "https://www.deutschlandfunk.de/podcast-104.xml"
NEW_FEED_URL = "https://www.deutschlandfunk.de/ganz-neu-100.xml"
PAGE = """
<span class="podcast-actions-title">Ganz neu</span>
<img class="internal-image" src="https://bilder.example/neu.jpg">
<a title="RSS Feed" href="/ganz-neu-100.xml">RSS Feed</a>"""
FEED = """<?xml version="1.0" encoding="utf-8"?>
<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" version="2.0"><channel>
<title>Der Tag - Deutschlandfunk Nova</title><description>Was heute wichtig war.</description>
<itunes:author>Deutschlandfunk</itunes:author>
<itunes:image href="https://bilder.example/tag.jpg"/>
<item><title>Alt</title><guid>guid-1</guid><pubDate>Tue, 22 Dec 2026 17:00:00 +0100</pubDate>
<enclosure url="https://podcast-mp3.dradio.de/alt.mp3" length="1" type="audio/mpeg"/>
<itunes:duration>10:00</itunes:duration></item>
<item><title>Neu</title><guid>guid-2</guid><pubDate>Wed, 23 Dec 2026 17:00:00 +0100</pubDate>
<enclosure url="https://podcast-mp3.dradio.de/neu.mp3" length="1" type="audio/mpeg"/>
<itunes:duration>20:00</itunes:duration></item>
</channel></rss>"""


class _Web:
    """The websites of the stations: serves prepared answers and counts the requests."""

    def __init__(self) -> None:
        self.answers: dict[str, tuple[int, str]] = {}
        self.requests: list[str] = []

    @asynccontextmanager
    async def get(
        self, url: str, raise_for_status: bool = False, **kwargs: Any
    ) -> AsyncGenerator[Any]:
        """Answer a request, with 503 for an address without a prepared answer."""
        self.requests.append(url)
        status, body = self.answers.get(url, (503, ""))

        def _raise_for_status() -> None:
            if status >= 400:
                raise aiohttp.ClientResponseError(Mock(), (), status=status)

        if raise_for_status:
            _raise_for_status()
        yield Mock(
            status=status,
            headers={},
            raise_for_status=_raise_for_status,
            text=AsyncMock(return_value=body),
            read=AsyncMock(return_value=body.encode()),
        )


@pytest.fixture
def web(mass: MusicAssistant, monkeypatch: pytest.MonkeyPatch) -> _Web:
    """Answer every web request of the server."""
    fake = _Web()
    monkeypatch.setattr(mass.http_session, "get", fake.get)
    return fake


@pytest.fixture
async def provider(mass: MusicAssistant, web: _Web) -> DeutschlandradioProvider:
    """Return the provider, set up the way the user interface does it."""
    step = await mass.config.setup_provider("deutschlandradio")
    assert step.result is not None
    loaded = mass.get_provider(step.result["instance_id"])
    assert isinstance(loaded, DeutschlandradioProvider)
    web.requests.clear()
    return loaded


async def test_browse(provider: DeutschlandradioProvider, web: _Web) -> None:
    """The root lists the stations; a station its radio, then its podcasts, page first."""
    web.answers[STATIONS["dlf"].podcasts_url] = (200, PAGE)
    folders = await provider.browse(f"{provider.instance_id}://")
    assert [folder.name for folder in folders] == [item.name for item in STATIONS.values()]
    assert isinstance(folders[0], BrowseFolder)

    running = set(provider.mass._tracked_tasks.values())
    items = await provider.browse(folders[0].path)
    # keeps the page in the cache
    await asyncio.gather(*(set(provider.mass._tracked_tasks.values()) - running))
    assert isinstance(items[0], Radio)
    assert isinstance(items[1], Podcast)
    assert (items[1].name, items[1].item_id) == ("Ganz neu", NEW_FEED_URL)
    assert items[1].image is not None
    assert items[1].image.path == "https://bilder.example/neu.jpg"
    # the bundled podcasts complete the page
    assert FEED_URL in {item.item_id for item in items}

    assert await provider.browse(folders[0].path) == items
    assert web.requests == [STATIONS["dlf"].podcasts_url]

    with pytest.raises(MediaNotFoundError):
        await provider.browse(f"{provider.instance_id}://unknown")


@pytest.mark.parametrize("answer", [(503, ""), (200, "<p>new layout</p>")])
async def test_browse_without_the_website(
    provider: DeutschlandradioProvider, web: _Web, answer: tuple[int, str]
) -> None:
    """The bundled podcasts serve while the page fails, without asking again each time."""
    web.answers[STATIONS["kultur"].podcasts_url] = answer
    first = await provider.browse(f"{provider.instance_id}://kultur")
    assert len(first) > 50
    assert len(await provider.browse(f"{provider.instance_id}://kultur")) == len(first)
    assert web.requests == [STATIONS["kultur"].podcasts_url]


async def test_search(provider: DeutschlandradioProvider) -> None:
    """All words have to match, and a podcast of two stations is found once."""
    found = await provider.search("nova FUNK", [MediaType.RADIO, MediaType.PODCAST])
    assert [radio.item_id for radio in found.radio] == ["nova"]
    found = await provider.search("bro tech", [MediaType.PODCAST])
    assert [podcast.name for podcast in found.podcasts] == ["Tech Bro Topia"]
    assert not (await provider.search("  ", [MediaType.PODCAST])).podcasts


async def test_podcast_and_episodes(provider: DeutschlandradioProvider, web: _Web) -> None:
    """A podcast lists its episodes newest first, and each of them can be found and played."""
    web.answers[FEED_URL] = (200, FEED)
    podcast = await provider.get_podcast(FEED_URL)
    assert (podcast.name, podcast.total_episodes) == ("Der Tag", 2)

    episodes = [episode async for episode in provider.get_podcast_episodes(FEED_URL)]
    assert [(item.name, item.position, item.duration) for item in episodes] == [
        ("Neu", 2, 1200),
        ("Alt", 1, 600),
    ]
    for episode in episodes:
        assert (await provider.get_podcast_episode(episode.item_id)).position == episode.position
    details = await provider.get_stream_details(episodes[0].item_id, MediaType.PODCAST_EPISODE)
    assert details.path == "https://podcast-mp3.dradio.de/neu.mp3"
    assert details.audio_format.content_type == ContentType.MP3

    for unknown in (f"{FEED_URL} nope", "nope"):
        with pytest.raises(MediaNotFoundError):
            await provider.get_podcast_episode(unknown)
        with pytest.raises(MediaNotFoundError):
            await provider.get_stream_details(unknown, MediaType.PODCAST_EPISODE)


async def test_foreign_feed_is_never_requested(
    provider: DeutschlandradioProvider, web: _Web
) -> None:
    """An id with another address is refused."""
    with pytest.raises(MediaNotFoundError):
        await provider.get_podcast("http://192.168.0.1/feed.xml")
    assert not web.requests


async def test_library_sync_keeps_a_podcast_whose_feed_fails(
    mass: MusicAssistant, provider: DeutschlandradioProvider, web: _Web
) -> None:
    """The sync refreshes the podcasts in the library, and drops none on an outage."""
    web.answers[FEED_URL] = (200, FEED)
    await mass.music.podcasts.add_item_to_library(await provider.get_podcast(FEED_URL))
    assert [item.item_id async for item in provider.get_library_podcasts()] == [FEED_URL]
    web.answers.clear()
    assert [item.item_id async for item in provider.get_library_podcasts()] == [FEED_URL]


async def test_radio_stream(mass: MusicAssistant, provider: DeutschlandradioProvider) -> None:
    """A station streams in the format from the settings."""
    details = await provider.get_stream_details("nova", MediaType.RADIO)
    assert details.path == "https://st03.sslstream.dlf.de/dlf/03/high/aac/stream.aac"
    assert details.audio_format.content_type == ContentType.AAC
    assert (await provider.get_radio("nova")).name == "Deutschlandfunk Nova"

    config = await mass.config.get_provider_config(provider.instance_id)
    config.values["stream_format"].value = "mp3"
    provider.config = config
    details = await provider.get_stream_details("dlf", MediaType.RADIO)
    assert details.path == "https://st01.sslstream.dlf.de/dlf/01/128/mp3/stream.mp3"
    assert details.audio_format.content_type == ContentType.MP3

    with pytest.raises(MediaNotFoundError):
        await provider.get_stream_details("unknown", MediaType.RADIO)
    with pytest.raises(UnplayableMediaError):
        await provider.get_stream_details("dlf", MediaType.TRACK)


async def test_song_on_display_gets_a_cover_once(
    mass: MusicAssistant, provider: DeutschlandradioProvider
) -> None:
    """A song shows at once and its cover follows; a repeat or a failure keeps both."""
    now = utc()
    station = STATIONS["nova"]
    answer = [
        {
            "livestreamId": station.livestream_id,
            "title": "Deutschlandfunk Nova",
            "clip": {
                "type": "music",
                "artist": "Patti Smith",
                "title": "Because the Night",
                "start": (now - timedelta(minutes=1)).isoformat(),
                "end": (now + timedelta(minutes=2)).isoformat(),
            },
        }
    ]
    fetch = AsyncMock(return_value=answer)
    provider._fetch_now_playing = fetch  # type: ignore[method-assign]

    async def _find_cover(details: Any) -> None:
        shown = details.stream_metadata
        assert shown.image_url == station.logo_url
        details.stream_metadata = StreamMetadata(
            title=shown.title, artist=shown.artist, image_url="https://covers.example/1.jpg"
        )

    lookup = AsyncMock(side_effect=_find_cover)
    mass.metadata.update_radio_stream_artwork = lookup  # type: ignore[method-assign]
    details = await provider.get_stream_details("nova", MediaType.RADIO)
    await provider._update_stream_metadata(details, 0)
    # the lookup runs in the background
    await asyncio.sleep(0)
    await provider._update_stream_metadata(details, 60)
    fetch.side_effect = aiohttp.ClientError
    await provider._update_stream_metadata(details, 120)
    assert details.stream_metadata_update_interval == MAX_UPDATE_INTERVAL
    assert details.stream_metadata is not None
    assert details.stream_metadata.artist == "Patti Smith"
    assert details.stream_metadata.image_url == "https://covers.example/1.jpg"
    lookup.assert_awaited_once()
