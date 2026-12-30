"""Constants for the Deutschlandradio provider."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from aiohttp import ClientTimeout

CONF_STREAM_FORMAT: Final[str] = "stream_format"
STREAM_FORMAT_AAC: Final[str] = "aac"
STREAM_FORMAT_MP3: Final[str] = "mp3"

STREAM_PATHS: Final[dict[str, str]] = {
    STREAM_FORMAT_AAC: "high/aac/stream.aac",
    STREAM_FORMAT_MP3: "128/mp3/stream.mp3",
}

REQUEST_TIMEOUT: Final[ClientTimeout] = ClientTimeout(total=30)
CATALOG_CACHE_SECONDS: Final[int] = 24 * 3600
# After a failed request the bundled podcast list serves alone for this long.
CATALOG_RETRY_SECONDS: Final[int] = 300
# News podcasts gain episodes several times a day.
FEED_CACHE_SECONDS: Final[int] = 3600

# The hosts Deutschlandradio publishes its podcast feeds on.
FEED_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "www.deutschlandfunk.de",
        "www.deutschlandfunkkultur.de",
        "www.deutschlandfunknova.de",
        "www.hoerspielundfeature.de",
        "www.kakadu.de",
    }
)


@dataclass(frozen=True)
class Station:
    """A radio station of Deutschlandradio."""

    name: str
    description: str
    # number of the station in the stream address
    stream_number: str
    website: str
    podcasts_url: str
    logo_url: str
    # id of the live stream at the program service of the ARD
    livestream_id: str

    def stream_url(self, stream_format: str) -> str:
        """
        Return the address of the live stream.

        :param stream_format: One of the keys of STREAM_PATHS.
        """
        number = self.stream_number
        return f"https://st{number}.sslstream.dlf.de/dlf/{number}/{STREAM_PATHS[stream_format]}"


_LOGO_URL: Final[str] = "https://rdns.deutschlandradio.de/radiodns/spi/3.1/logos/{}_600x600.png"

STATION_NOVA: Final[str] = "nova"

STATIONS: Final[dict[str, Station]] = {
    "dlf": Station(
        name="Deutschlandfunk",
        description="Nachrichten, Politik, Wirtschaft, Wissenschaft und Kultur.",
        stream_number="01",
        website="https://www.deutschlandfunk.de/",
        podcasts_url="https://www.deutschlandfunk.de/podcasts",
        logo_url=_LOGO_URL.format("dlf/Dlf"),
        livestream_id="urn:ard:permanent-livestream:0eb08467930ac916",
    ),
    "kultur": Station(
        name="Deutschlandfunk Kultur",
        description="Kultur, Musik, Literatur, Hörspiel und Debatten.",
        stream_number="02",
        website="https://www.deutschlandfunkkultur.de/",
        podcasts_url="https://www.deutschlandfunkkultur.de/program-and-podcast",
        logo_url=_LOGO_URL.format("dlfkultur/DlfKultur"),
        livestream_id="urn:ard:permanent-livestream:cebe33d197d96083",
    ),
    STATION_NOVA: Station(
        name="Deutschlandfunk Nova",
        description="Wissen, Gesellschaft und neue Musik.",
        stream_number="03",
        website="https://www.deutschlandfunknova.de/",
        podcasts_url="https://www.deutschlandfunknova.de/podcasts",
        logo_url=_LOGO_URL.format("dlfnova/DlfNova"),
        livestream_id="urn:ard:permanent-livestream:852d5b4d3a03126f",
    ),
}
