"""Test reading the podcast pages of the Deutschlandradio stations."""

from music_assistant.providers.deutschlandradio.catalog import (
    CatalogEntry,
    is_feed_url,
    load_bundled_catalog,
    merge_entries,
    parse_podcasts_page,
)
from music_assistant.providers.deutschlandradio.constants import STATIONS

DLF_URL = STATIONS["dlf"].podcasts_url
NOVA_URL = STATIONS["nova"].podcasts_url


def _dialog(title: str, feed: str, image: str = "https://bilder.example/cover.jpg") -> str:
    """Return a podcast as the pages of Deutschlandfunk and Kultur show it."""
    return f"""
    <li class="list-item"><div class="b-podcast-teaser">
      <img class="internal-image" src="https://bilder.example/wide.jpg">
      <a href="/page.html" title="Sendung"><p>Podcast:</p><h4 class="series-title">Teaser</h4></a>
      <h2><span class="podcast-actions-prefix">Podcast</span>
      <span class="podcast-actions-title">{title}</span></h2>
      <img class="internal-image u-ratio" src="{image}">
      <a class="podcast-actions-link" title="ARD Sounds" href="https://www.ardsounds.de/x/">
        <span>ARD Sounds</span></a>
      <a class="podcast-actions-link" title="RSS Feed" href="{feed}"><span>RSS Feed</span></a>
    </div></li>"""


def test_podcast_page_lists_title_cover_and_feed() -> None:
    """A podcast has the title and cover of its own dialog, and a relative link is resolved."""
    html = _dialog("Fakten &amp; Fragen", "/fakten-100.xml") + _dialog(
        "Zweiter", "https://www.kakadu.de/zwei-100.xml", "/zwei.jpg"
    )
    assert parse_podcasts_page("dlf", DLF_URL, html) == [
        CatalogEntry(
            "Fakten & Fragen",
            "https://www.deutschlandfunk.de/fakten-100.xml",
            "https://bilder.example/cover.jpg",
        ),
        CatalogEntry(
            "Zweiter",
            "https://www.kakadu.de/zwei-100.xml",
            "https://www.deutschlandfunk.de/zwei.jpg",
        ),
    ]


def test_podcast_page_skips_nameless_foreign_and_repeated_feeds() -> None:
    """A feed without a title or on another host is left out, a repeated one is listed once."""
    html = (
        _dialog("", "/a.xml")
        + _dialog("Fremd", "https://evil.example/b.xml")
        + _dialog("Gut", "/c.xml")
        + _dialog("Gut noch einmal", "/c.xml")
    )
    assert [entry.name for entry in parse_podcasts_page("dlf", DLF_URL, html)] == ["Gut"]


def test_nova_page_builds_the_feed_from_the_link() -> None:
    """Only covers count, not text links, and a podcast without a feed is left out."""
    html = """
    <a href="/podcasts/download/update">Unboxing News</a>
    <li><a href="/podcasts/download/ab-21"><figure>
      <img src="https://static.example/ff.jpg" alt="Facts &amp; Feelings"></figure></a></li>
    <li><a href="/podcasts/download/netzbasteln"><img src="/n.jpg" alt="Netzbasteln"></a></li>
    <a href="/leben"><img src="/x.jpg" alt="Leben"></a>"""
    assert parse_podcasts_page("nova", NOVA_URL, html) == [
        CatalogEntry(
            "Facts & Feelings",
            "https://www.deutschlandfunknova.de/podcast/ab-21",
            "https://static.example/ff.jpg",
        )
    ]


def test_bundled_catalog_is_valid() -> None:
    """Every station has bundled podcasts, all with a name and an accepted, unique feed."""
    catalog = load_bundled_catalog()
    assert catalog.keys() == STATIONS.keys()
    for entries in catalog.values():
        assert entries
        assert all(entry.name and is_feed_url(entry.feed_url) for entry in entries)
        assert len(merge_entries(entries)) == len(entries)


def test_is_feed_url_accepts_only_https_on_known_hosts() -> None:
    """Other hosts, schemes and disguised hosts are refused."""
    assert is_feed_url("https://www.deutschlandfunk.de/podcast-104.xml")
    assert not is_feed_url("http://www.deutschlandfunk.de/podcast-104.xml")
    assert not is_feed_url("https://www.deutschlandfunk.de.evil.example/a.xml")
    assert not is_feed_url("https://www.deutschlandfunk.de@evil.example/a.xml")
    assert not is_feed_url("file:///etc/passwd")
    assert not is_feed_url("https://[broken")
