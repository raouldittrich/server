"""The podcasts of a station: read from its website, completed by a bundled list."""

from __future__ import annotations

import json
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Final
from urllib.parse import urljoin, urlsplit

from mashumaro import DataClassDictMixin

from .constants import FEED_HOSTS, STATION_NOVA

FEEDS_FILE: Final[Path] = Path(__file__).parent / "feeds.json"

_NOVA_PODCAST_PATH: Final[str] = "/podcasts/download/"
_NOVA_FEED_URL: Final[str] = "https://www.deutschlandfunknova.de/podcast/{}"
# Still listed on the website, but their feed address only redirects to a web page.
_NOVA_WITHOUT_FEED: Final[frozenset[str]] = frozenset({"eine-stunde-medien", "netzbasteln"})


@dataclass(frozen=True)
class CatalogEntry(DataClassDictMixin):
    """A podcast as the catalog lists it."""

    name: str
    feed_url: str
    image_url: str | None = None


def is_feed_url(url: str) -> bool:
    """
    Return whether an address can be a podcast feed of Deutschlandradio.

    :param url: The address to check.
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.netloc in FEED_HOSTS


def load_bundled_catalog() -> dict[str, list[CatalogEntry]]:
    """Return the bundled podcasts per station id. Reads a file, so run it in a thread."""
    data = json.loads(FEEDS_FILE.read_text(encoding="utf-8"))
    return {
        station_id: [CatalogEntry(entry["name"], entry["feed_url"]) for entry in entries]
        for station_id, entries in data.items()
    }


def merge_entries(*sources: list[CatalogEntry]) -> list[CatalogEntry]:
    """
    Return the podcasts of all sources without duplicates, an earlier source goes first.

    :param sources: The podcast lists to merge.
    """
    merged: dict[str, CatalogEntry] = {}
    for entries in sources:
        for entry in entries:
            merged.setdefault(entry.feed_url, entry)
    return list(merged.values())


def parse_podcasts_page(station_id: str, page_url: str, html: str) -> list[CatalogEntry]:
    """
    Return the podcasts on the podcast page of a station.

    :param station_id: The id of the station the page belongs to.
    :param page_url: The address of the page, which its links are relative to.
    :param html: The page.
    """
    parser_class = _NovaPageParser if station_id == STATION_NOVA else _PodcastPageParser
    parser = parser_class(page_url)
    parser.feed(html)
    parser.close()
    return merge_entries(parser.entries)


class _PageParser(HTMLParser):
    """Base for the parsers of the podcast pages."""

    def __init__(self, page_url: str) -> None:
        """
        Initialize the parser.

        :param page_url: The address of the page, which its links are relative to.
        """
        super().__init__()
        self.page_url = page_url
        self.entries: list[CatalogEntry] = []

    def _add(self, name: str, feed_url: str, image_url: str | None) -> None:
        """Add a podcast, unless it has no name or its feed is not one of Deutschlandradio."""
        name = " ".join(name.split())
        if name and is_feed_url(feed_url):
            self.entries.append(CatalogEntry(name, feed_url, image_url))


class _PodcastPageParser(_PageParser):
    """
    Parser for the podcast pages of Deutschlandfunk and Deutschlandfunk Kultur.

    Every podcast has a dialog with its title, its cover and then the links to subscribe to it.
    """

    def __init__(self, page_url: str) -> None:
        """
        Initialize the parser.

        :param page_url: The address of the page, which its links are relative to.
        """
        super().__init__(page_url)
        self._title = ""
        self._image_url: str | None = None
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Handle the start of a tag."""
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if tag == "span" and "podcast-actions-title" in classes:
            self._title = ""
            self._image_url = None
            self._in_title = True
        elif tag == "img" and "internal-image" in classes and attributes.get("src"):
            self._image_url = urljoin(self.page_url, attributes["src"])
        elif tag == "a" and attributes.get("title") == "RSS Feed" and attributes.get("href"):
            self._add(self._title, urljoin(self.page_url, attributes["href"]), self._image_url)

    def handle_endtag(self, tag: str) -> None:
        """Handle the end of a tag."""
        if tag == "span":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        """Handle text."""
        if self._in_title:
            self._title += data


class _NovaPageParser(_PageParser):
    """
    Parser for the podcast page of Deutschlandfunk Nova.

    The page shows a cover per podcast that links to its page; the feed has the same name.
    """

    def __init__(self, page_url: str) -> None:
        """
        Initialize the parser.

        :param page_url: The address of the page, which its links are relative to.
        """
        super().__init__(page_url)
        self._slug: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Handle the start of a tag."""
        attributes = dict(attrs)
        if tag == "a":
            path = urlsplit(attributes.get("href") or "").path
            _, found, slug = path.partition(_NOVA_PODCAST_PATH)
            self._slug = slug.strip("/") if found else None
        elif tag == "img" and self._slug and self._slug not in _NOVA_WITHOUT_FEED:
            source = attributes.get("src")
            self._add(
                attributes.get("alt") or "",
                _NOVA_FEED_URL.format(self._slug),
                urljoin(self.page_url, source) if source else None,
            )

    def handle_endtag(self, tag: str) -> None:
        """Handle the end of a tag."""
        if tag == "a":
            self._slug = None
