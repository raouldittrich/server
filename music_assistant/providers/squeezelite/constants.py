"""Constants for the Squeezelite player provider."""

from __future__ import annotations

from aioslimproto.models import ButtonCode
from aioslimproto.models import PlayerState as SlimPlayerState
from aioslimproto.models import VisualisationType as SlimVisualisationType
from music_assistant_models.config_entries import ConfigEntry, ConfigValueOption
from music_assistant_models.enums import ConfigEntryType, PlaybackState, RepeatMode

CONF_CLI_TELNET_PORT = "cli_telnet_port"
CONF_CLI_JSON_PORT = "cli_json_port"
CONF_DISCOVERY = "discovery"
CONF_PORT = "port"
DEFAULT_SLIMPROTO_PORT = 3483
CONF_DISPLAY = "display"
CONF_VISUALIZATION = "visualization"
CONF_STORED_VOLUME = "stored_volume"
CONF_STORED_POWER = "stored_power"
CONF_STORED_MUTED = "stored_muted"
# category for caching previous player state (bumped to invalidate old format)
CACHE_CATEGORY_PREV_STATE = 1

DEFAULT_PLAYER_VOLUME = 20
DEFAULT_VISUALIZATION = SlimVisualisationType.NONE
# The size of a cover the image proxy serves to a player: the one players are handed elsewhere,
# so an app that shows the cover large gets a sharp one and a SqueezePlay scales it down itself.
PLAYER_ARTWORK_SIZE = 512

# Sample rates offered to a player, up to the MaxSampleRate it reports: 44.1 kHz and up, or the
# lower rates of slimproto's strm command for a player that cannot play 44.1 kHz.
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)
LOW_SAMPLE_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000)

# Players on Logitech firmware, which take the stream format only from the start command.
LOGITECH_FIRMWARE_DEVICE_TYPES = frozenset(
    {"squeezebox", "squeezebox2", "transporter", "receiver", "controller", "boom"}
)

STATE_MAP = {
    SlimPlayerState.BUFFERING: PlaybackState.PLAYING,
    SlimPlayerState.BUFFER_READY: PlaybackState.PLAYING,
    SlimPlayerState.PAUSED: PlaybackState.PAUSED,
    SlimPlayerState.PLAYING: PlaybackState.PLAYING,
    SlimPlayerState.STOPPED: PlaybackState.IDLE,
}

# The preset buttons of a device, by the number of the preset they play.
PRESET_BY_BUTTON = {
    ButtonCode.PRESET_1: 1,
    ButtonCode.PRESET_2: 2,
    ButtonCode.PRESET_3: 3,
    ButtonCode.PRESET_4: 4,
    ButtonCode.PRESET_5: 5,
    ButtonCode.PRESET_6: 6,
}

# The entries of the menu of a device that are about the device itself; the other entries
# have the id of the player to take the music over from or to join.
MENU_ID_OWN_MUSIC = "own_music"
MENU_ID_LEAVE_GROUP = "leave_group"

# The CLI command of the entry in the home menu of a device that draws its own menus, such as a
# Squeezebox Radio. Without an argument it lists the players that play; the arguments act on the
# player given as source, or on the group the device plays in.
CLI_TRANSFER_COMMAND = "ma_transfer"
CLI_TRANSFER_FROM = "from"
CLI_TRANSFER_JOIN = "join"
CLI_TRANSFER_LEAVE = "leave"
HOME_MENU_ITEM = {
    "id": CLI_TRANSFER_COMMAND,
    "node": "home",
    "text": "Take over or join",
    # right after what the device lists first, with its icon for synchronized players
    "weight": 12,
    "iconStyle": "hm_settingsSync",
    "actions": {"go": {"player": 0, "cmd": [CLI_TRANSFER_COMMAND]}},
}

REPEATMODE_MAP = {RepeatMode.OFF: 0, RepeatMode.ONE: 1, RepeatMode.ALL: 2}
REPEATMODE_BY_LMS_VALUE = {str(value): mode for mode, value in REPEATMODE_MAP.items()}

CONF_ENTRY_DISPLAY = ConfigEntry(
    key=CONF_DISPLAY,
    type=ConfigEntryType.BOOLEAN,
    default_value=False,
    required=False,
    advanced=True,
)
CONF_ENTRY_VISUALIZATION = ConfigEntry(
    key=CONF_VISUALIZATION,
    type=ConfigEntryType.STRING,
    default_value=DEFAULT_VISUALIZATION.value,
    options=[
        ConfigValueOption(x.value, title=x.name.replace("_", " ").title())
        for x in SlimVisualisationType
    ],
    required=False,
    advanced=True,
    depends_on=CONF_DISPLAY,
)
