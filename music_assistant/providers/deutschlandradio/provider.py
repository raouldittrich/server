"""Deutschlandradio Music Provider for Music Assistant."""

from __future__ import annotations

import asyncio
import copy
import time
from collections.abc import AsyncGenerator, Sequence
from typing import Any

import aiohttp
from music_assistant_models.config_entries import ConfigEntry, ConfigValueOption
from music_assistant_models.enums import (
    ConfigEntryType,
    ContentType,
    ImageType,
    LinkType,
    MediaType,
    StreamType,
)
from music_assistant_models.errors import (
    MediaNotFoundError,
    ProviderUnavailableError,
    RateLimited,
    UnplayableMediaError,
)
from music_assistant_models.media_items import (
    AudioFormat,
    BrowseFolder,
    ItemMapping,
    MediaItemImage,
    MediaItemLink,
    MediaItemTranscriptCue,
    MediaItemType,
    Podcast,
    PodcastEpisode,
    ProviderMapping,
    Radio,
    SearchResults,
)
from music_assistant_models.streamdetails import StreamDetails, StreamMetadata

from music_assistant.controllers.cache import BYPASS_CACHE, use_cache
from music_assistant.controllers.streams.constants import STREAMDETAILS_INBAND_TITLE_HANDOFF_KEY
from music_assistant.helpers.datetime import utc
from music_assistant.helpers.podcast_parsers import (
    enrich_episode_chapters,
    find_episode_stream_url,
    find_episode_transcripts,
    get_cached_podcast,
    get_episode_positions,
    get_episode_transcript,
    parse_podcast,
    parse_podcast_episode,
    refresh_cached_podcast,
)
from music_assistant.helpers.throttle_retry import ThrottlerManager, parse_retry_after
from music_assistant.models.music_provider import MusicProvider

from .catalog import (
    CatalogEntry,
    is_feed_url,
    load_bundled_catalog,
    merge_entries,
    parse_podcasts_page,
)
from .constants import (
    CATALOG_CACHE_SECONDS,
    CATALOG_RETRY_SECONDS,
    CONF_STREAM_FORMAT,
    FEED_CACHE_SECONDS,
    REQUEST_TIMEOUT,
    STATIONS,
    STREAM_FORMAT_AAC,
    STREAM_FORMAT_MP3,
    STREAM_PATHS,
)
from .now_playing import (
    MAX_UPDATE_INTERVAL,
    NOW_PLAYING_CACHE_SECONDS,
    NOW_PLAYING_URL,
    next_update_interval,
    parse_on_air,
)

# the item on display, kept with the stream so a repeat does not replace a found cover
SHOWN_KEY = "deutschlandradio_shown"


class DeutschlandradioProvider(MusicProvider):
    """Radio and podcasts of Deutschlandfunk, Deutschlandfunk Kultur and Deutschlandfunk Nova."""

    # for the websites and feeds of the stations
    _throttler: ThrottlerManager
    _now_playing_throttler: ThrottlerManager
    _bundled_catalog: dict[str, list[CatalogEntry]]
    _catalog_retry_at: dict[str, float]

    @property
    def max_concurrent_streams(self) -> None:
        """Allow unlimited concurrent upstream source streams."""
        return None

    @property
    def supported_media_types(self) -> set[MediaType]:
        """Return the media types this provider can serve."""
        return {MediaType.PODCAST, MediaType.RADIO}

    async def get_config_entries(self) -> tuple[ConfigEntry, ...]:
        """Return the configuration (options) entries for this provider."""
        return (
            ConfigEntry(
                key=CONF_STREAM_FORMAT,
                type=ConfigEntryType.STRING,
                required=False,
                default_value=STREAM_FORMAT_AAC,
                options=[
                    ConfigValueOption(STREAM_FORMAT_AAC),
                    ConfigValueOption(STREAM_FORMAT_MP3),
                ],
            ),
        )

    async def handle_async_init(self) -> None:
        """Handle async initialization of the provider."""
        self._throttler = ThrottlerManager(rate_limit=5, period=1)
        # a playing station asks again later, so a call fails at once on a cooldown
        self._now_playing_throttler = ThrottlerManager(
            rate_limit=2, period=1, foreground_waits_out_cooldown=False
        )
        self._catalog_retry_at = {}
        self._bundled_catalog = await asyncio.to_thread(load_bundled_catalog)

    async def browse(self, path: str) -> Sequence[MediaItemType | ItemMapping | BrowseFolder]:
        """
        Browse the stations, and the live radio and podcasts of a station.

        :param path: The path to browse, (e.g. provider_id://dlf).
        """
        station_id = path.split("://", 1)[1].strip("/")
        if not station_id:
            return [
                BrowseFolder(
                    item_id=item_id,
                    provider=self.instance_id,
                    path=f"{self.instance_id}://{item_id}",
                    name=station.name,
                    image=self._image(station.logo_url),
                )
                for item_id, station in STATIONS.items()
            ]
        if station_id not in STATIONS:
            raise MediaNotFoundError(f"Unknown station: {station_id}")
        entries = await self._get_catalog(station_id)
        return [
            self._create_radio(station_id),
            *(self._create_podcast(station_id, entry) for entry in entries),
        ]

    async def search(
        self, search_query: str, media_types: list[MediaType], limit: int = 5
    ) -> SearchResults:
        """
        Find stations and podcasts by their name.

        :param search_query: Search query.
        :param media_types: A list of media_types to include.
        :param limit: Number of items to return in the search (per type).
        """
        results = SearchResults()
        words = search_query.casefold().split()
        if not words:
            return results
        if MediaType.RADIO in media_types:
            results.radio = [
                self._create_radio(station_id)
                for station_id, station in STATIONS.items()
                if _matches(words, station.name)
            ][:limit]
        if MediaType.PODCAST in media_types:
            catalogs = await asyncio.gather(*(self._get_catalog(item) for item in STATIONS))
            # a podcast that several stations list is found once
            found: dict[str, Podcast] = {}
            for station_id, entries in zip(STATIONS, catalogs, strict=True):
                for entry in entries:
                    if entry.feed_url not in found and _matches(words, entry.name):
                        found[entry.feed_url] = self._create_podcast(station_id, entry)
            results.podcasts = list(found.values())[:limit]
        return results

    async def get_library_podcasts(self) -> AsyncGenerator[Podcast]:
        """Refresh the podcasts the user added to the library."""
        podcasts = await self.mass.music.podcasts.get_library_items_by_prov_id(
            provider_instance=self.instance_id
        )
        for podcast in podcasts:
            mapping = next(
                (
                    mapping
                    for mapping in podcast.provider_mappings
                    if mapping.provider_instance == self.instance_id
                ),
                None,
            )
            if mapping is None:
                continue
            try:
                feed = await self._get_feed(mapping.item_id, refresh=True)
            except (MediaNotFoundError, ProviderUnavailableError, RateLimited) as err:
                self.logger.warning("Could not refresh podcast %s: %s", podcast.name, err)
                # yield it as it is, a podcast left out would be removed from the library
                podcast.item_id = mapping.item_id
                podcast.provider_mappings = {mapping}
                yield podcast
                continue
            yield self._parse_podcast(mapping.item_id, feed)

    async def get_radio(self, prov_radio_id: str) -> Radio:
        """Get full radio details by id."""
        if prov_radio_id not in STATIONS:
            raise MediaNotFoundError(f"Unknown radio station: {prov_radio_id}")
        return self._create_radio(prov_radio_id)

    async def get_podcast(self, prov_podcast_id: str) -> Podcast:
        """Get full podcast details by id."""
        feed = await self._get_feed(prov_podcast_id, refresh=BYPASS_CACHE.get())
        return self._parse_podcast(prov_podcast_id, feed)

    async def get_podcast_episodes(self, prov_podcast_id: str) -> AsyncGenerator[PodcastEpisode]:
        """Get all episodes of a podcast, newest first."""
        feed = await self._get_feed(prov_podcast_id, refresh=BYPASS_CACHE.get())
        episodes = sorted(
            feed.get("episodes", []), key=lambda item: item.get("published") or 0, reverse=True
        )
        positions = get_episode_positions(episodes)
        for position, episode in zip(positions, episodes, strict=True):
            if parsed := self._parse_episode(prov_podcast_id, feed, episode, position):
                yield parsed
            await asyncio.sleep(0)

    async def get_podcast_episode(self, prov_episode_id: str) -> PodcastEpisode:
        """Get full podcast episode details by id."""
        feed_url, _ = _split_episode_id(prov_episode_id)
        feed = await self._get_feed(feed_url)
        episodes = feed.get("episodes", [])
        positions = get_episode_positions(episodes)
        for position, episode in zip(positions, episodes, strict=True):
            parsed = self._parse_episode(feed_url, feed, episode, position)
            if parsed is None or parsed.item_id != prov_episode_id:
                continue
            await enrich_episode_chapters(
                session=self.mass.http_session,
                chapters_json_url=episode.get("chapters_json_url"),
                mass_episode=parsed,
            )
            return parsed
        raise MediaNotFoundError("Podcast episode not found")

    async def get_podcast_episode_transcript(
        self, prov_episode_id: str
    ) -> tuple[str | None, list[MediaItemTranscriptCue] | None]:
        """Get the transcript for a podcast episode."""
        feed_url, guid_or_stream_url = _split_episode_id(prov_episode_id)
        feed = await self._get_feed(feed_url)
        return await get_episode_transcript(
            mass=self.mass,
            provider_instance_id=self.instance_id,
            transcripts=find_episode_transcripts(
                parsed_feed=feed, guid_or_stream_url=guid_or_stream_url
            ),
        )

    async def get_stream_details(self, item_id: str, media_type: MediaType) -> StreamDetails:
        """Get streamdetails for a radio station or a podcast episode."""
        if media_type == MediaType.RADIO:
            return self._get_radio_stream_details(item_id)
        if media_type != MediaType.PODCAST_EPISODE:
            raise UnplayableMediaError(f"Unsupported media type: {media_type}")
        feed_url, guid_or_stream_url = _split_episode_id(item_id)
        stream_url = find_episode_stream_url(
            parsed_feed=await self._get_feed(feed_url), guid_or_stream_url=guid_or_stream_url
        )
        if stream_url is None:
            raise MediaNotFoundError("Podcast episode not found")
        return StreamDetails(
            provider=self.instance_id,
            item_id=item_id,
            audio_format=AudioFormat(content_type=ContentType.try_parse(stream_url)),
            media_type=MediaType.PODCAST_EPISODE,
            stream_type=StreamType.HTTP,
            path=stream_url,
            can_seek=True,
            allow_seek=True,
        )

    def _get_radio_stream_details(self, station_id: str) -> StreamDetails:
        """Return the stream details of a station."""
        if station_id not in STATIONS:
            raise MediaNotFoundError(f"Unknown radio station: {station_id}")
        stream_format = str(self.config.get_value(CONF_STREAM_FORMAT))
        if stream_format not in STREAM_PATHS:
            stream_format = STREAM_FORMAT_AAC
        return StreamDetails(
            provider=self.instance_id,
            item_id=station_id,
            audio_format=AudioFormat(content_type=ContentType.try_parse(stream_format)),
            media_type=MediaType.RADIO,
            stream_type=StreamType.HTTP,
            path=STATIONS[station_id].stream_url(stream_format),
            can_seek=False,
            allow_seek=False,
            # the queue asks for the metadata once playback runs, so the start waits for nothing
            stream_metadata_update_callback=self._update_stream_metadata,
            data={STREAMDETAILS_INBAND_TITLE_HANDOFF_KEY: True},
        )

    async def _get_catalog(self, station_id: str) -> list[CatalogEntry]:
        """Return the podcasts of a station, only the bundled ones while its website fails."""
        entries: list[CatalogEntry] = []
        if time.monotonic() >= self._catalog_retry_at.get(station_id, 0):
            try:
                entries = await self._fetch_catalog(station_id)
            except (aiohttp.ClientError, TimeoutError, ValueError, RateLimited) as err:
                self._catalog_retry_at[station_id] = time.monotonic() + CATALOG_RETRY_SECONDS
                self.logger.warning(
                    "Could not read the podcasts of %s, using the bundled list: %r",
                    STATIONS[station_id].name,
                    err,
                )
        return merge_entries(entries, self._bundled_catalog.get(station_id, []))

    @use_cache(CATALOG_CACHE_SECONDS, base_class=CatalogEntry, allow_expired_cache=True)
    async def _fetch_catalog(self, station_id: str) -> list[CatalogEntry]:
        """
        Return the podcasts on the website of a station.

        :param station_id: The id of the station.
        :raises ValueError: When the page lists no podcasts, so its layout has changed.
        """
        url = STATIONS[station_id].podcasts_url
        async with (
            self._throttler.acquire(),
            self.mass.http_session.get(url, timeout=REQUEST_TIMEOUT) as response,
        ):
            _respect_retry_after(self._throttler, response)
            response.raise_for_status()
            html = await response.text()
        entries = await asyncio.to_thread(parse_podcasts_page, station_id, url, html)
        if not entries:
            raise ValueError(f"No podcasts found on {url}")
        return entries

    async def _get_feed(self, feed_url: str, refresh: bool = False) -> dict[str, Any]:
        """
        Return the parsed feed of a podcast.

        :param feed_url: The address of the feed, which is also the id of the podcast.
        :param refresh: Whether to read the feed again instead of using the cached one.
        """
        if not is_feed_url(feed_url):
            raise MediaNotFoundError(f"Not a podcast of Deutschlandradio: {feed_url}")
        get_feed = refresh_cached_podcast if refresh else get_cached_podcast
        async with self._throttler.acquire():
            return await get_feed(
                mass=self.mass,
                provider_instance_id=self.instance_id,
                feed_url=feed_url,
                cache_expiration=FEED_CACHE_SECONDS,
            )

    async def _update_stream_metadata(
        self, stream_details: StreamDetails, elapsed_time: int
    ) -> None:
        """
        Show the song, the report or the program that plays on a station now.

        :param stream_details: The stream details of the station to update.
        :param elapsed_time: Elapsed playback time in seconds (unused, the station is live).
        """
        station = STATIONS[stream_details.item_id]
        try:
            answer = await self._fetch_now_playing(station.livestream_id)
        except (aiohttp.ClientError, TimeoutError, ValueError, RateLimited) as err:
            # says nothing about what plays, so the last known metadata stays
            self.logger.debug("Could not get what plays on %s: %s", station.name, err)
            stream_details.stream_metadata_update_interval = MAX_UPDATE_INTERVAL
            return
        now = utc()
        on_air = parse_on_air(answer, station.livestream_id, now)
        stream_details.stream_metadata_update_interval = next_update_interval(on_air, now)
        if on_air is None:
            stream_details.data.pop(SHOWN_KEY, None)
            stream_details.stream_metadata = None
            return
        if stream_details.data.get(SHOWN_KEY) == on_air.key:
            return
        stream_details.data[SHOWN_KEY] = on_air.key
        shown = on_air.metadata(station.logo_url)
        stream_details.stream_metadata = shown
        if on_air.is_song and on_air.artist:
            # the service only has the station logo. In the background, so a slow lookup
            # does not hold up the title
            self.mass.create_task(
                self._show_found_cover(stream_details, on_air.key, shown),
                task_name="deutschlandradio_radio_cover",
            )

    async def _show_found_cover(
        self, stream_details: StreamDetails, shown_key: str, shown: StreamMetadata
    ) -> None:
        """
        Look up a cover for the song on display and show it, unless the station moved on.

        :param stream_details: The stream details of the station.
        :param shown_key: The key of the song the lookup is for.
        :param shown: The metadata of the song as shown now.
        """
        # the lookup replaces the metadata it is given, so it gets a copy
        lookup = copy.copy(stream_details)
        lookup.stream_metadata = shown
        # the lookup announces its own result, but on the copy; done below instead
        lookup.queue_id = None
        await self.mass.metadata.update_radio_stream_artwork(lookup)
        found = lookup.stream_metadata
        if found == shown or stream_details.data.get(SHOWN_KEY) != shown_key:
            return
        stream_details.stream_metadata = found
        if stream_details.queue_id:
            self.mass.player_queues.signal_update(stream_details.queue_id)

    @use_cache(NOW_PLAYING_CACHE_SECONDS)
    async def _fetch_now_playing(self, livestream_id: str) -> Any:
        """
        Return the answer of the program service for one live stream.

        :param livestream_id: The id of the live stream to ask for.
        """
        async with (
            self._now_playing_throttler.acquire(),
            self.mass.http_session.get(
                NOW_PLAYING_URL, params={"ids": livestream_id}, timeout=REQUEST_TIMEOUT
            ) as response,
        ):
            _respect_retry_after(self._now_playing_throttler, response)
            response.raise_for_status()
            return await response.json(content_type=None)

    def _create_radio(self, station_id: str) -> Radio:
        """Return the live radio of a station."""
        station = STATIONS[station_id]
        radio = Radio(
            item_id=station_id,
            provider=self.instance_id,
            name=station.name,
            provider_mappings={self._mapping(station_id)},
        )
        radio.metadata.description = station.description
        radio.metadata.links = {MediaItemLink(type=LinkType.WEBSITE, url=station.website)}
        radio.metadata.add_image(self._image(station.logo_url))
        return radio

    def _create_podcast(self, station_id: str, entry: CatalogEntry) -> Podcast:
        """Return a podcast as the catalog lists it, without reading its feed."""
        station = STATIONS[station_id]
        podcast = Podcast(
            item_id=entry.feed_url,
            provider=self.instance_id,
            name=entry.name,
            publisher=station.name,
            provider_mappings={self._mapping(entry.feed_url)},
        )
        podcast.metadata.add_image(self._image(entry.image_url or station.logo_url))
        return podcast

    def _parse_podcast(self, feed_url: str, feed: dict[str, Any]) -> Podcast:
        """Return a podcast with the details of its feed."""
        podcast = parse_podcast(
            feed_url=feed_url, parsed_feed=feed, instance_id=self.instance_id, domain=self.domain
        )
        podcast.name = _podcast_name(podcast.name)
        return podcast

    def _parse_episode(
        self, feed_url: str, feed: dict[str, Any], episode: dict[str, Any], position: int
    ) -> PodcastEpisode | None:
        """Return an episode of a feed, or None when it has no audio."""
        return parse_podcast_episode(
            episode=episode,
            prov_podcast_id=feed_url,
            position=position,
            podcast_cover=feed.get("cover_url"),
            podcast_name=_podcast_name(feed.get("title", "")),
            instance_id=self.instance_id,
            domain=self.domain,
        )

    def _mapping(self, item_id: str) -> ProviderMapping:
        """Return the provider mapping of an item."""
        return ProviderMapping(
            item_id=item_id, provider_domain=self.domain, provider_instance=self.instance_id
        )

    def _image(self, url: str) -> MediaItemImage:
        """Return a picture of an item."""
        return MediaItemImage(
            type=ImageType.THUMB, path=url, provider=self.instance_id, remotely_accessible=True
        )


def _respect_retry_after(throttler: ThrottlerManager, response: aiohttp.ClientResponse) -> None:
    """Hold back the next requests of a throttler when the server asks to wait."""
    if response.status >= 400 and (
        retry_after := parse_retry_after(response.headers.get("Retry-After"))
    ):
        throttler.set_cooldown(retry_after)


def _matches(words: list[str], name: str) -> bool:
    """Return whether a name contains all words of a search."""
    name = name.casefold()
    return all(word in name for word in words)


def _podcast_name(title: str) -> str:
    """Return the title of a feed without the station that some feeds add to it."""
    for station in STATIONS.values():
        if shortened := title.removesuffix(f" - {station.name}"):
            title = shortened
    return title


def _split_episode_id(item_id: str) -> tuple[str, str]:
    """Return the feed address and the guid (or stream address) of an episode id."""
    feed_url, separator, guid_or_stream_url = item_id.partition(" ")
    if not separator:
        raise MediaNotFoundError(f"Invalid podcast episode id: {item_id}")
    return feed_url, guid_or_stream_url
