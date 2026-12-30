# Deutschlandradio provider

Live radio and podcasts of the three stations of Deutschlandradio: Deutschlandfunk, Deutschlandfunk
Kultur and Deutschlandfunk Nova.
There is no account and no official API; everything comes from public pages and feeds.

## Why not only ARD Sounds

The ARD Sounds provider carries the three stations too, but not all of their podcasts. In
December 2026 the stations listed about 147 podcasts and ARD Sounds had 82 of them.

## Layout

| File | Purpose |
| --- | --- |
| `provider.py` | The music provider: browse, search, library refresh, playback |
| `catalog.py` | Reads the podcast pages of the stations and merges them with the bundled list |
| `feeds.json` | The bundled podcast list per station |
| `now_playing.py` | Reads the program service of the ARD |
| `constants.py` | The stations, their addresses and the cache times |

## Item ids

- Radio: the key of the station in `STATIONS` (`dlf`, `kultur`, `nova`)
- Podcast: the address of its RSS feed. Only the hosts in `FEED_HOSTS` are accepted, so an id
  can not make the server read any other address.
- Episode: the feed address, a space, then the guid (or the audio address without a usable guid)

## Podcast catalog

One page per station lists its podcasts:

- Deutschlandfunk and Kultur: each podcast has a dialog with a title
  (`span.podcast-actions-title`), a cover (`img.internal-image`) and a link titled `RSS Feed`.
- Nova: each cover links to `/podcasts/download/<name>`, the feed is `/podcast/<name>`.

The page is cached for a day and an expired copy is served while a new one is read. `feeds.json`
is merged in after it, for two reasons: it serves alone when a page can not be read or its layout
has changed, and it holds podcasts that still have a feed but are no longer on the page (mostly
programs that ended in November 2026). To drop or add such a podcast, edit `feeds.json`.

Browsing and searching never read a feed; that happens when a podcast is opened.

## Episodes

Feeds are cached for an hour. A feed holds up to about 100 episodes, older ones are not listed.
The library sync reads the feeds of the podcasts in the library again. A podcast whose feed fails
stays in the library.

## What plays now

The program service of the ARD (`programm-api.ard.de`) also covers the three stations. A song shows
with its artist, a report with the name of its program, otherwise the program itself shows. The
service has no covers for these stations, so the cover of a song is looked up by Music Assistant.
Titles are timed by the studio, so they can change a few seconds before the listener hears it.
