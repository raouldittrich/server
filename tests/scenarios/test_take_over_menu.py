"""The menu of a Squeezebox Boom to take over the music of another player or to join it."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from aioslimproto.models import ButtonCode, MenuItem, SlimEvent
from aioslimproto.models import EventType as SlimEventType
from aioslimproto.models import PlayerState as SlimPlayerState
from music_assistant_models.enums import PlaybackState

from music_assistant.providers.squeezelite.constants import MENU_ID_LEAVE_GROUP, MENU_ID_OWN_MUSIC
from music_assistant.providers.squeezelite.player import SqueezelitePlayer

from .harness import TEST_TRACK_URI, FakeProtocol, Scenario
from .test_commands import OTHER_TRACK_URI, _names, _plays
from .test_grouping import _group, _player_id, _speakers


class Boom:
    """The keys and the display of a Boom that plays through a speaker of the scenario."""

    def __init__(self, scenario: Scenario, speaker: FakeProtocol) -> None:
        """
        Initialize the Boom.

        :param speaker: The speaker that stands in for the audio output of the Boom.
        """
        self.player_id = _player_id(scenario, speaker)
        self.client = MagicMock(
            forward_play_key=True,
            state=SlimPlayerState.STOPPED,
            show_menu=AsyncMock(),
            play=AsyncMock(),
        )
        self.logger = MagicMock()
        self._scenario = scenario
        self._protocol = SqueezelitePlayer.__new__(SqueezelitePlayer)
        self._protocol.mass = scenario.mass
        self._protocol._player = scenario.mass.players.get_player(self.player_id)
        self._protocol.client = self.client
        self._protocol.logger = self.logger

    async def press_play(self) -> list[tuple[str, str]] | None:
        """Press play; return the id and text of the entries of the menu that opens, if any."""
        return await self._press(ButtonCode.PLAY)

    async def press_add(self) -> list[tuple[str, str]] | None:
        """Press add; return the id and text of the entries of the menu that opens, if any."""
        return await self._press(ButtonCode.ADD)

    async def _press(self, button: ButtonCode) -> list[tuple[str, str]] | None:
        self.client.show_menu.reset_mock()
        await self._send(
            SlimEventType.PLAYER_BTN_EVENT,
            {"type": "butn", "timestamp": 1, "button": button},
        )
        # the client opens no menu without entries
        if not (call := self.client.show_menu.await_args) or not call.args[0]:
            return None
        items: list[MenuItem] = call.args[0]
        return [(item.id, item.text) for item in items]

    async def select(self, menu_id: str, button: ButtonCode = ButtonCode.OK) -> None:
        """Select an entry of the menu, by default with the knob."""
        await self._send(SlimEventType.PLAYER_MENU_SELECT, {"id": menu_id, "button": button})

    async def _send(self, event_type: SlimEventType, data: dict[str, object]) -> None:
        self._protocol.handle_slim_event(SlimEvent(event_type, "boom", data))
        # not idle(): a queue that plays on may have a save of its state due any time
        await self._scenario.advance(15)


async def _boom_and_speakers(
    scenario: Scenario, *names: str
) -> tuple[Boom, FakeProtocol, list[str]]:
    """Return a Boom, its output, and the ids of the players of other speakers."""
    _provider, (output, *others) = await _speakers(scenario, "Boom", *names)
    return Boom(scenario, output), output, [_player_id(scenario, other) for other in others]


async def test_play_works_as_before_while_no_other_player_plays(scenario: Scenario) -> None:
    """A paused other player is not offered, and the own music starts at once."""
    boom, _output, (kitchen_id,) = await _boom_and_speakers(scenario, "Kitchen")
    await scenario.play(boom.player_id)
    await scenario.mass.players.cmd_stop(boom.player_id)
    await scenario.play(kitchen_id)
    await scenario.mass.players.cmd_pause(kitchen_id)
    await scenario.idle()

    assert await boom.press_play() is None

    assert _plays(scenario, boom.player_id) == (PlaybackState.PLAYING, [TEST_TRACK_URI])
    boom.client.play.assert_not_called()


async def test_play_resumes_a_paused_boom_while_no_other_player_plays(
    scenario: Scenario,
) -> None:
    """The device resumes by itself, without a command of the player controller."""
    boom, output, _others = await _boom_and_speakers(scenario)
    boom.client.state = SlimPlayerState.PAUSED
    output.commands.clear()

    assert await boom.press_play() is None

    boom.client.play.assert_awaited_once_with()
    assert output.commands == []


async def test_the_menu_takes_the_music_over_at_its_position(scenario: Scenario) -> None:
    """The other player stops and the Boom plays on from where it was."""
    boom, output, (office_id, kitchen_id) = await _boom_and_speakers(scenario, "Office", "Kitchen")
    await scenario.play(office_id, OTHER_TRACK_URI)
    await scenario.play(kitchen_id)
    await scenario.advance(30)

    # nothing to resume: the Boom has no music of its own; sorted by name
    assert await boom.press_play() == [(kitchen_id, "Kitchen"), (office_id, "Office")]
    assert _plays(scenario, boom.player_id) == (PlaybackState.IDLE, [])

    await boom.select(office_id)

    assert _plays(scenario, office_id) == (PlaybackState.IDLE, [])
    assert _plays(scenario, boom.player_id) == (PlaybackState.PLAYING, [OTHER_TRACK_URI])
    assert _plays(scenario, kitchen_id) == (PlaybackState.PLAYING, [TEST_TRACK_URI])
    assert "play_media" in _names(output)
    queue = scenario.queue(boom.player_id)
    assert queue is not None
    assert queue.corrected_elapsed_time >= 30


async def test_own_stopped_music_comes_first_and_leaves_the_others_alone(
    scenario: Scenario,
) -> None:
    """Resuming the own music does not stop the other player."""
    boom, _output, (kitchen_id,) = await _boom_and_speakers(scenario, "Kitchen")
    await scenario.play(boom.player_id, OTHER_TRACK_URI)
    await scenario.mass.players.cmd_stop(boom.player_id)
    await scenario.play(kitchen_id)

    assert await boom.press_play() == [
        (MENU_ID_OWN_MUSIC, "Resume here"),
        (kitchen_id, "Kitchen"),
    ]
    await boom.select(MENU_ID_OWN_MUSIC)

    assert _plays(scenario, boom.player_id) == (PlaybackState.PLAYING, [OTHER_TRACK_URI])
    assert _plays(scenario, kitchen_id) == (PlaybackState.PLAYING, [TEST_TRACK_URI])


async def test_a_boom_that_plays_offers_only_the_others(scenario: Scenario) -> None:
    """There is nothing to resume, and its own music is not offered."""
    boom, _output, (kitchen_id,) = await _boom_and_speakers(scenario, "Kitchen")
    await scenario.play(boom.player_id)
    await scenario.play(kitchen_id)

    assert await boom.press_play() == [(kitchen_id, "Kitchen")]


@pytest.mark.parametrize("group_type", ["sync_group", "universal_group"])
async def test_a_group_that_plays_is_one_entry(scenario: Scenario, group_type: str) -> None:
    """Its members are not offered next to it, and the music of the whole group moves."""
    boom, _output, members = await _boom_and_speakers(scenario, "Kitchen", "Office")
    group_id = await _group(scenario, group_type, *members)
    await scenario.play(group_id)

    assert await boom.press_play() == [(group_id, "Downstairs")]
    await boom.select(group_id)

    assert _plays(scenario, boom.player_id) == (PlaybackState.PLAYING, [TEST_TRACK_URI])
    assert _plays(scenario, group_id) == (PlaybackState.IDLE, [])


@pytest.mark.parametrize("group_type", ["sync_group", "universal_group"])
async def test_the_group_the_boom_plays_in_is_not_offered(
    scenario: Scenario, group_type: str
) -> None:
    """The Boom already plays that music."""
    boom, _output, (kitchen_id, office_id) = await _boom_and_speakers(scenario, "Kitchen", "Office")
    group_id = await _group(scenario, group_type, boom.player_id, kitchen_id)
    await scenario.play(group_id)
    await scenario.play(office_id, OTHER_TRACK_URI)

    assert await boom.press_play() == [(office_id, "Office")]

    await _stop(scenario, group_id)


async def test_a_source_that_paused_meanwhile_still_plays_on_the_boom(scenario: Scenario) -> None:
    """The choice was made while the other player still played."""
    boom, _output, (kitchen_id,) = await _boom_and_speakers(scenario, "Kitchen")
    await scenario.play(kitchen_id)
    await boom.press_play()
    await scenario.mass.players.cmd_pause(kitchen_id)
    await scenario.idle()

    await boom.select(kitchen_id)

    assert _plays(scenario, boom.player_id) == (PlaybackState.PLAYING, [TEST_TRACK_URI])


async def test_a_source_that_was_emptied_meanwhile_changes_nothing(scenario: Scenario) -> None:
    """The failure is logged and the own music of the Boom is kept."""
    boom, _output, (kitchen_id,) = await _boom_and_speakers(scenario, "Kitchen")
    await scenario.play(boom.player_id, OTHER_TRACK_URI)
    await scenario.mass.players.cmd_stop(boom.player_id)
    await scenario.play(kitchen_id)
    await boom.press_play()
    scenario.mass.player_queues.clear(kitchen_id)
    await scenario.idle()

    await boom.select(kitchen_id)

    boom.logger.warning.assert_called_once()
    assert _plays(scenario, boom.player_id) == (PlaybackState.IDLE, [OTHER_TRACK_URI])


async def _stop(scenario: Scenario, player_id: str) -> None:
    """Stop a group, which takes a while that the shutdown of the server does not wait for."""
    stop = await scenario.command(scenario.mass.players.cmd_stop(player_id))
    await scenario.advance(10)
    await stop


def _synced_to(scenario: Scenario, player_id: str) -> str | None:
    player = scenario.player(player_id)
    assert player is not None
    return player.synced_to


async def test_add_joins_the_player_that_plays_on(scenario: Scenario) -> None:
    """The other player plays on without a new start and the own queue of the Boom is kept."""
    _provider, (output, kitchen) = await _speakers(scenario, "Boom", "Kitchen")
    boom, kitchen_id = Boom(scenario, output), _player_id(scenario, kitchen)
    await scenario.play(boom.player_id, OTHER_TRACK_URI)
    await scenario.mass.players.cmd_stop(boom.player_id)
    await scenario.play(kitchen_id)
    await scenario.advance(30)
    kitchen.commands.clear()

    # no entry for the own music: add never resumes it
    assert await boom.press_add() == [(kitchen_id, "Kitchen")]
    await boom.select(kitchen_id)

    assert _synced_to(scenario, boom.player_id) == kitchen_id
    assert _names(kitchen) == ["set_members"]
    assert _plays(scenario, kitchen_id) == (PlaybackState.PLAYING, [TEST_TRACK_URI])
    assert _plays(scenario, boom.player_id) == (PlaybackState.PLAYING, [OTHER_TRACK_URI])


async def test_the_key_decides_in_either_menu(scenario: Scenario) -> None:
    """Play takes over in the menu of add, and add joins in the menu of play."""
    boom, _output, (kitchen_id,) = await _boom_and_speakers(scenario, "Kitchen")
    await scenario.play(kitchen_id)

    await boom.press_play()
    await boom.select(kitchen_id, ButtonCode.ADD)
    assert _synced_to(scenario, boom.player_id) == kitchen_id

    await scenario.mass.players.cmd_ungroup(boom.player_id)
    await boom.press_add()
    await boom.select(kitchen_id, ButtonCode.PLAY)
    assert _synced_to(scenario, boom.player_id) is None
    assert _plays(scenario, kitchen_id) == (PlaybackState.IDLE, [])
    assert _plays(scenario, boom.player_id) == (PlaybackState.PLAYING, [TEST_TRACK_URI])


async def test_the_knob_follows_the_menu_opened_last(scenario: Scenario) -> None:
    """A menu of play after one of add takes over again."""
    boom, _output, (kitchen_id,) = await _boom_and_speakers(scenario, "Kitchen")
    await scenario.play(kitchen_id)
    await boom.press_add()
    await boom.press_play()

    await boom.select(kitchen_id)

    assert _plays(scenario, boom.player_id) == (PlaybackState.PLAYING, [TEST_TRACK_URI])
    assert _plays(scenario, kitchen_id) == (PlaybackState.IDLE, [])


async def test_add_does_nothing_on_the_own_music(scenario: Scenario) -> None:
    """It is there to be resumed, not to be joined."""
    boom, _output, (kitchen_id,) = await _boom_and_speakers(scenario, "Kitchen")
    await scenario.play(boom.player_id, OTHER_TRACK_URI)
    await scenario.mass.players.cmd_stop(boom.player_id)
    await scenario.play(kitchen_id)
    await boom.press_play()

    await boom.select(MENU_ID_OWN_MUSIC, ButtonCode.ADD)

    assert _plays(scenario, boom.player_id) == (PlaybackState.IDLE, [OTHER_TRACK_URI])


async def test_add_opens_no_menu_while_no_other_player_plays(scenario: Scenario) -> None:
    """A paused player is not offered, and nothing starts."""
    boom, _output, (kitchen_id,) = await _boom_and_speakers(scenario, "Kitchen")
    await scenario.play(kitchen_id)
    await scenario.mass.players.cmd_pause(kitchen_id)
    await scenario.idle()

    assert await boom.press_add() is None
    assert _plays(scenario, boom.player_id) == (PlaybackState.IDLE, [])


async def test_a_player_that_can_not_be_joined_is_only_offered_by_play(scenario: Scenario) -> None:
    """Its music can be taken over all the same."""
    _provider, (output, kitchen) = await _speakers(scenario, "Boom", "Kitchen", grouping=False)
    boom, kitchen_id = Boom(scenario, output), _player_id(scenario, kitchen)
    await scenario.play(kitchen_id)

    assert await boom.press_add() is None
    assert await boom.press_play() == [(kitchen_id, "Kitchen")]


async def test_a_boom_that_joined_can_leave(scenario: Scenario) -> None:
    """The way out comes first, and the other player plays on."""
    boom, _output, (kitchen_id, office_id) = await _boom_and_speakers(scenario, "Kitchen", "Office")
    await scenario.play(kitchen_id)
    await scenario.play(office_id, OTHER_TRACK_URI)
    await boom.press_add()
    await boom.select(kitchen_id)

    assert await boom.press_add() == [
        (MENU_ID_LEAVE_GROUP, "Leave group"),
        (office_id, "Office"),
    ]
    await boom.select(MENU_ID_LEAVE_GROUP)

    assert _synced_to(scenario, boom.player_id) is None
    assert _plays(scenario, boom.player_id) == (PlaybackState.IDLE, [])
    assert _plays(scenario, kitchen_id) == (PlaybackState.PLAYING, [TEST_TRACK_URI])


async def test_a_boom_that_joined_can_join_another_player(scenario: Scenario) -> None:
    """It leaves the first one by itself."""
    boom, _output, (kitchen_id, office_id) = await _boom_and_speakers(scenario, "Kitchen", "Office")
    await scenario.play(kitchen_id)
    await scenario.play(office_id, OTHER_TRACK_URI)
    await boom.press_add()
    await boom.select(kitchen_id)
    await boom.press_add()

    await boom.select(office_id)

    assert _synced_to(scenario, boom.player_id) == office_id
    assert _plays(scenario, kitchen_id) == (PlaybackState.PLAYING, [TEST_TRACK_URI])


@pytest.mark.parametrize("group_type", ["sync_group", "universal_group"])
async def test_add_joins_and_leaves_a_group(scenario: Scenario, group_type: str) -> None:
    """The Boom becomes one more member, and the group plays on once it left."""
    boom, _output, members = await _boom_and_speakers(scenario, "Kitchen", "Office")
    group_id = await _group(scenario, group_type, *members)
    await scenario.play(group_id)

    assert await boom.press_add() == [(group_id, "Downstairs")]
    await boom.select(group_id)
    group = scenario.player(group_id)
    assert group is not None
    assert boom.player_id in group.group_members

    assert await boom.press_add() == [(MENU_ID_LEAVE_GROUP, "Leave group")]
    await boom.select(MENU_ID_LEAVE_GROUP)
    group = scenario.player(group_id)
    assert group is not None
    assert set(group.group_members) == set(members)
    assert _plays(scenario, group_id) == (PlaybackState.PLAYING, [TEST_TRACK_URI])

    await _stop(scenario, group_id)


@pytest.mark.parametrize("group_type", ["sync_group", "universal_group"])
async def test_a_group_with_fixed_members_is_neither_joined_nor_left(
    scenario: Scenario, group_type: str
) -> None:
    """To take a fixed member out would end the music of the whole group."""
    boom, _output, (kitchen_id, office_id) = await _boom_and_speakers(scenario, "Kitchen", "Office")
    group_id = await _group(scenario, group_type, boom.player_id, kitchen_id, dynamic=False)
    await scenario.play(group_id)
    assert await boom.press_add() is None

    await _stop(scenario, group_id)
    other = Boom(scenario, scenario.protocol("sonos_office"))
    assert other.player_id == office_id
    await scenario.play(group_id)
    assert await other.press_add() is None

    await _stop(scenario, group_id)
