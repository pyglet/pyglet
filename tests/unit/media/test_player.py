import gc
import weakref
from unittest.mock import MagicMock

import pyglet
from tests import mock
import random
import unittest

from pyglet.media.player import AudioPlayer, GaplessAudioPlayer, VideoPlayer, PlayerGroup
from pyglet.media.codecs.base import AudioData, AudioFormat, LoopingSource, VideoFormat, Source
from pyglet.media.exceptions import MediaException

class VideoTestPlayer(VideoPlayer):
    def _create_sprite(self) -> None:
        pass

    @staticmethod
    def _check_ffmpeg_availability() -> None:
        pass


class SeekableSource(Source):
    def seek(self, timestamp: float) -> None:
        pass


class LoopTestSource(Source):
    def __init__(self, data, audio_format):
        self._data = data
        self._cursor = 0
        self.audio_format = audio_format
        self.video_format = None
        self.info = None
        self._duration = len(data) / audio_format.bytes_per_second

    def get_queue_source(self):
        return type(self)(self._data, self.audio_format)

    def get_audio_data(self, num_bytes):
        data = self._data[self._cursor:self._cursor + num_bytes]
        if not data:
            return None
        self._cursor += len(data)
        return AudioData(data, len(data))

    def seek_to_frame(self, frame):
        self._cursor = frame * self.audio_format.bytes_per_frame


class PlayerTestCase(unittest.TestCase):
    # Default values to use
    audio_format_1 = AudioFormat(1, 8, 11025)
    audio_format_2 = AudioFormat(2, 8, 11025)
    audio_format_3 = AudioFormat(2, 16, 44100)
    video_format_1 = VideoFormat(800, 600)
    video_format_2 = VideoFormat(1920, 1280)
    video_format_2.frame_rate = 25

    def setUp(self):
        self.audio_player = AudioPlayer()

        # Create a batch with a magic-mocked context.
        batch = pyglet.graphics.Batch(MagicMock())
        self.video_player = VideoTestPlayer(batch)

        self._get_audio_driver_patcher = mock.patch('pyglet.media.player.get_audio_driver')
        self.mock_get_audio_driver = self._get_audio_driver_patcher.start()
        self.mock_audio_driver = self.mock_get_audio_driver.return_value
        self.mock_audio_driver_player = self.mock_audio_driver.create_audio_player.return_value

        self._clock_patcher = mock.patch('pyglet.clock')
        self.mock_clock = self._clock_patcher.start()

        self._texture_patcher = mock.patch('pyglet.graphics.Texture.create')
        self.mock_texture_create = self._texture_patcher.start()
        self.mock_texture = self.mock_texture_create.return_value
        # Need to do this as side_effect instead of return_value, or reset_mock will recurse
        self.mock_texture.get_transform.side_effect = lambda flip_y: self.mock_texture

    def tearDown(self):
        self._get_audio_driver_patcher.stop()
        self._clock_patcher.stop()
        self._texture_patcher.stop()

    def test_video_player_uses_default_batch_and_its_context(self) -> None:
        context = MagicMock()
        batch = pyglet.graphics.Batch(context)
        with mock.patch('pyglet.graphics.get_default_batch', return_value=batch):
            player = VideoTestPlayer()

        self.assertIs(player.batch, batch)
        self.assertIs(player._context, context)

    def test_video_position_defaults_to_origin(self):
        self.assertEqual(self.video_player.position, (0, 0, 0))

    def test_video_position_updates_sprite_including_depth(self):
        sprite = self.video_player._sprite = MagicMock()
        position = (10.5, 20.5, -3.5)

        self.video_player.position = position

        self.assertEqual(self.video_player.position, position)
        self.assertEqual(sprite.position, position)

    def test_video_sprite_created_at_stored_position(self):
        self.video_player.position = (10.5, 20.5, -3.5)
        self.video_player._texture = self.mock_texture

        with mock.patch('pyglet.sprite.Sprite') as sprite_class:
            VideoPlayer._create_sprite(self.video_player)

        sprite_class.assert_called_once_with(
            self.mock_texture, x=10.5, y=20.5, z=-3.5, batch=self.video_player.batch)
        self.assertIs(self.video_player._sprite, sprite_class.return_value)

    def test_video_xy_position_preserves_depth(self):
        sprite = self.video_player._sprite = MagicMock()
        self.video_player.position = (10.5, 20.5, -3.5)

        self.video_player.position = (30.5, 40.5)

        self.assertEqual(self.video_player.position, (30.5, 40.5, -3.5))
        self.assertEqual(sprite.position, (30.5, 40.5, -3.5))

    def test_video_xy_position_preserves_default_depth_before_sprite_creation(self):
        self.video_player.position = (10.5, 20.5)

        self.assertEqual(self.video_player.position, (10.5, 20.5, 0))

    def test_video_position_can_reset_depth_to_zero(self):
        sprite = self.video_player._sprite = MagicMock()
        self.video_player.position = (10.5, 20.5, -3.5)

        self.video_player.position = (30.5, 40.5, 0)

        self.assertEqual(self.video_player.position, (30.5, 40.5, 0))
        self.assertEqual(sprite.position, (30.5, 40.5, 0))

    def reset_mocks(self):
        # These mocks will recursively reset their children
        self.mock_get_audio_driver.reset_mock()
        self.mock_clock.reset_mock()
        self.mock_texture_create.reset_mock()

    def create_mock_source(self, audio_format, video_format):
        mock_source = mock.MagicMock(spec=Source)
        type(mock_source).audio_format = mock.PropertyMock(return_value=audio_format)
        type(mock_source).video_format = mock.PropertyMock(return_value=video_format)
        type(mock_source.get_queue_source.return_value).audio_format = mock.PropertyMock(return_value=audio_format)
        type(mock_source.get_queue_source.return_value).video_format = mock.PropertyMock(return_value=video_format)
        type(mock_source.get_queue_source.return_value).duration = mock.PropertyMock(return_value=None)
        if video_format:
            mock_source.video_format.frame_rate = 30
        return mock_source

    def set_video_data_for_mock_source(self, mock_source, timestamp_data_pairs):
        """Make the given mock source return video data. Video data is given in pairs of
        timestamp and data to return."""
        def _get_frame():
            if timestamp_data_pairs:
                current_frame = timestamp_data_pairs.pop(0)
                return current_frame[1]

        def _get_timestamp():
            if timestamp_data_pairs:
                return timestamp_data_pairs[0][0]
        queue_source = mock_source.get_queue_source.return_value
        queue_source.get_next_video_timestamp.side_effect = _get_timestamp
        queue_source.get_next_video_frame.side_effect = _get_frame

    def assert_not_playing_yet(self, player, current_source=None):
        """Assert the the player did not start playing yet."""
        self.assertFalse(self.mock_get_audio_driver.called, msg='No audio driver required yet')
        self.assertAlmostEqual(player.time, 0.)
        self.assert_not_playing(player, current_source)

    def assert_not_playing(self, player, current_source=None):
        self._assert_playing(player, False, current_source)

    def assert_now_playing(self, player, current_source):
        self._assert_playing(player, True, current_source)

    def _assert_playing(self, player, playing, current_source=None):
        self.assertEqual(player.playing, playing)
        queued_source = (current_source.get_queue_source.return_value
                         if current_source is not None
                         else None)
        self.assertIs(player.source, queued_source)

    def assert_driver_player_created_for(self, player, source):
        """Assert that a driver specific audio player is created to play back given source"""
        self._assert_player_created_for(player, self.mock_get_audio_driver, self.mock_audio_driver, source)

    def _assert_player_created_for(self, player, mock_get_audio_driver, mock_audio_driver, source):
        mock_get_audio_driver.assert_called_once_with()
        self.assertEqual(mock_audio_driver.create_audio_player.call_count, 1)
        call_args = mock_audio_driver.create_audio_player.call_args
        args, kwargs = call_args
        arg_source, arg_player = args
        self.assertIs(arg_source, source.get_queue_source.return_value)
        self.assertIs(arg_player, player)

    def assert_no_new_driver_player_created(self):
        """Assert that no new driver specific audio player is created."""
        self.assertFalse(self.mock_get_audio_driver.called, msg='No new audio driver should be created')

    # def assert_in_current_play_list(self, *sources):
    #     self.assertIsNotNone(self.current_play_list, msg='No previous call to create driver player')

    #     queue_sources = deque(source.get_queue_source.return_value for source in sources)
    #     self.assertSequenceEqual(self.current_play_list._sources, queue_sources)

    def assert_driver_player_destroyed(self):
        self.mock_audio_driver_player.delete.assert_called_once_with()

    def assert_driver_player_not_destroyed(self):
        self.assertFalse(self.mock_audio_driver_player.delete.called)

    def assert_silent_driver_player_destroyed(self):
        self.mock_silent_audio_driver_player.delete.assert_called_once_with()

    def assert_driver_player_started(self):
        self.mock_audio_driver_player.play.assert_called_once_with()

    def assert_driver_player_stopped(self):
        self.mock_audio_driver_player.stop.assert_called_once_with()

    def assert_driver_player_cleared(self):
        self.mock_audio_driver_player.clear.assert_called_once_with()

    def assert_source_seek(self, source, time):
        source.get_queue_source.return_value.seek.assert_called_once_with(time)

    def assert_new_texture_created(self, video_format):
        self.mock_texture_create.assert_called_once_with(video_format.width, video_format.height)

    def assert_no_new_texture_created(self):
        self.assertFalse(self.mock_texture_create.called)

    def assert_texture_updated(self, frame_data):
        self.mock_texture.upload.assert_called_once_with(frame_data, 0, 0, 0)

    def assert_texture_not_updated(self):
        self.assertFalse(self.mock_texture.upload.called)

    def assert_update_texture_scheduled(self):
        self.mock_clock.schedule_once.assert_called_once_with(self.video_player.update_texture, 0)

    def assert_update_texture_unscheduled(self):
        self.mock_clock.unschedule.assert_called_with(self.video_player.update_texture)

    def pretend_player_at_time(self, player, t):
        player._timer.set_time(t)

    def pretend_silent_driver_player_at_time(self, t):
        self.mock_silent_audio_driver_player.get_time.return_value = t

    def test_queue_single_audio_source_and_play(self):
        """Queue a single audio source and start playing it."""

        mock_source = self.create_mock_source(self.audio_format_1, None)
        self.audio_player.queue(mock_source)
        self.assert_not_playing_yet(self.audio_player, mock_source)

        self.audio_player.play()
        self.assert_driver_player_created_for(self.audio_player, mock_source)
        self.assert_driver_player_started()
        self.assert_now_playing(self.audio_player, mock_source)

    def test_stop_stops_playback_and_clears_queue(self):
        source1 = self.create_mock_source(self.audio_format_1, None)
        source2 = self.create_mock_source(self.audio_format_1, None)
        self.audio_player.queue([source1, source2])
        self.audio_player.play()

        self.reset_mocks()
        self.audio_player.stop()

        self.assert_driver_player_stopped()
        self.assert_driver_player_cleared()
        self.assert_not_playing(self.audio_player)
        self.assertFalse(self.audio_player._playlists)

    def test_stopped_player_gc_deletes_driver_player(self):
        source = self.create_mock_source(self.audio_format_1, None)
        player = AudioPlayer()
        player.queue(source)
        driver_player = MagicMock()
        player._audio_player = driver_player
        player._playing = True
        player.stop()

        player_ref = weakref.ref(player)
        del player
        gc.collect()

        self.assertIsNone(player_ref())
        driver_player.delete.assert_called_once_with()

    def test_set_loop_count_on_current_looping_source(self):
        source = LoopingSource.from_frames(
            LoopTestSource(b'0123456789', self.audio_format_1),
            loop_start=2,
            loop_end=5,
            loop_count=-1,
        )
        self.audio_player.queue(source)

        self.audio_player.set_loop_count(2)

        self.assertEqual(self.audio_player.source.loop_count, 2)
        self.assertEqual(source.loop_count, -1)

    def test_set_loop_count_requires_looping_source(self):
        self.audio_player.queue(self.create_mock_source(self.audio_format_1, None))

        with self.assertRaises(ValueError):
            self.audio_player.set_loop_count(1)


    def test_queue_multiple_audio_sources_same_format_and_play(self):
        """Queue multiple audio sources using the same audio format and start playing."""
        mock_source1 = self.create_mock_source(self.audio_format_1, None)
        mock_source2 = self.create_mock_source(self.audio_format_1, None)
        mock_source3 = self.create_mock_source(self.audio_format_1, None)

        self.audio_player.queue(mock_source1)
        self.assert_not_playing_yet(self.audio_player, mock_source1)

        self.audio_player.queue(mock_source2)
        self.assert_not_playing_yet(self.audio_player, mock_source1)

        self.audio_player.queue(mock_source3)
        self.assert_not_playing_yet(self.audio_player, mock_source1)

        self.audio_player.play()
        self.assert_driver_player_created_for(self.audio_player, mock_source1)
        self.assert_driver_player_started()
        self.assert_now_playing(self.audio_player, mock_source1)

    def test_queue_multiple_audio_sources_different_format_and_play_and_skip(self):
        """Queue multiple audio sources having different formats and start playing. Different
        formats should be played by separate driver players."""
        mock_source1 = self.create_mock_source(self.audio_format_1, None)
        mock_source2 = self.create_mock_source(self.audio_format_2, None)
        mock_source3 = self.create_mock_source(self.audio_format_3, None)

        self.audio_player.queue(mock_source1)
        self.assert_not_playing_yet(self.audio_player, mock_source1)

        self.audio_player.queue(mock_source2)
        self.assert_not_playing_yet(self.audio_player, mock_source1)

        self.audio_player.queue(mock_source3)
        self.assert_not_playing_yet(self.audio_player, mock_source1)

        self.audio_player.play()
        self.assert_driver_player_created_for(self.audio_player, mock_source1)
        self.assert_driver_player_started()
        self.assert_now_playing(self.audio_player, mock_source1)

        self.reset_mocks()
        self.audio_player.next_source()
        self.assert_driver_player_destroyed()
        self.assert_driver_player_created_for(self.audio_player, mock_source2)
        self.assert_driver_player_started()
        self.assert_now_playing(self.audio_player, mock_source2)

        self.reset_mocks()
        self.audio_player.next_source()
        self.assert_driver_player_destroyed()
        self.assert_driver_player_created_for(self.audio_player, mock_source3)
        self.assert_driver_player_started()
        self.assert_now_playing(self.audio_player, mock_source3)

    def test_queue_multiple_audio_sources_same_format_and_play_and_skip(self):
        """When multiple audio sources with the same format are queued, they are played
        using the same driver player. Skipping to the next source is just advancing the
        source group.
        """
        mock_source1 = self.create_mock_source(self.audio_format_1, None)
        mock_source2 = self.create_mock_source(self.audio_format_1, None)
        mock_source3 = self.create_mock_source(self.audio_format_1, None)

        self.audio_player.queue(mock_source1)
        self.audio_player.queue(mock_source2)
        self.audio_player.queue(mock_source3)

        self.audio_player.play()
        self.assert_driver_player_created_for(self.audio_player, mock_source1)
        self.assert_driver_player_started()
        self.assert_now_playing(self.audio_player, mock_source1)

        self.reset_mocks()
        self.audio_player.next_source()
        self.assert_driver_player_not_destroyed()
        self.assert_no_new_driver_player_created()
        self.assert_now_playing(self.audio_player, mock_source2)

        self.reset_mocks()
        self.audio_player.next_source()
        self.assert_driver_player_not_destroyed()
        self.assert_no_new_driver_player_created()
        self.assert_now_playing(self.audio_player, mock_source3)

    def test_on_eos(self):
        """The player receives on_eos for every source, but does not need to do anything.
        """
        mock_source1 = self.create_mock_source(self.audio_format_1, None)
        mock_source2 = self.create_mock_source(self.audio_format_1, None)
        mock_source3 = self.create_mock_source(self.audio_format_1, None)

        self.audio_player.queue(mock_source1)
        self.audio_player.queue(mock_source2)
        self.audio_player.queue(mock_source3)

        self.audio_player.play()
        self.assert_driver_player_created_for(self.audio_player, mock_source1)
        self.assert_driver_player_started()

        self.reset_mocks()
        self.audio_player.dispatch_event('on_eos')
        self.assert_driver_player_not_destroyed()

    def test_player_stops_after_last_eos(self):
        """If the last playlist source is eos, the player stops."""
        mock_source = self.create_mock_source(self.audio_format_1, None)
        self.audio_player.queue(mock_source)
        self.assert_not_playing_yet(self.audio_player, mock_source)

        self.audio_player.play()
        self.assert_driver_player_created_for(self.audio_player, mock_source)
        self.assert_driver_player_started()
        self.assert_now_playing(self.audio_player, mock_source)

        self.reset_mocks()
        self.audio_player.dispatch_event('on_eos')
        self.assert_driver_player_destroyed()
        self.assert_not_playing(self.audio_player, None)

    def test_eos_events(self):
        """Test receiving various eos events: on source eos,
        on playlist exhausted and on player eos and on player next source.
        """
        on_eos_mock = mock.MagicMock(return_value=None)
        self.audio_player.event('on_eos')(on_eos_mock)
        on_player_eos_mock = mock.MagicMock(return_value=None)
        self.audio_player.event('on_player_eos')(on_player_eos_mock)
        on_player_next_source_mock = mock.MagicMock(return_value=None)
        self.audio_player.event('on_player_next_source')(on_player_next_source_mock)

        def reset_eos_mocks():
            on_eos_mock.reset_mock()
            on_player_eos_mock.reset_mock()
            on_player_next_source_mock.reset_mock()

        def assert_eos_events_received(on_eos=False, on_player_eos=False,
                                       on_player_next_source=False):
            self.assertEqual(on_eos_mock.called, on_eos)
            self.assertEqual(on_player_eos_mock.called, on_player_eos)
            self.assertEqual(on_player_next_source_mock.called, on_player_next_source)

        mock_source1 = self.create_mock_source(self.audio_format_1, None)
        mock_source2 = self.create_mock_source(self.audio_format_1, None)
        mock_source3 = self.create_mock_source(self.audio_format_2, None)

        self.audio_player.queue(mock_source1)
        self.audio_player.queue(mock_source2)
        self.audio_player.queue(mock_source3)
        self.assert_not_playing_yet(self.audio_player, mock_source1)

        self.audio_player.play()
        self.assert_driver_player_created_for(self.audio_player, mock_source1)

        self.reset_mocks()
        reset_eos_mocks()
        # Pretend the current source in the group was eos and next source started
        self.audio_player.dispatch_event('on_eos')
        self.assert_driver_player_not_destroyed()
        assert_eos_events_received(on_eos=True, on_player_next_source=True)
        self.assertEqual(len(self.audio_player._playlists), 2)

        # Pretend playlist is exhausted. Should be no more sources to play.
        self.audio_player.dispatch_event('on_eos')
        self.reset_mocks()
        reset_eos_mocks()
        self.audio_player.dispatch_event('on_eos')
        self.assert_not_playing(self.audio_player, None)
        assert_eos_events_received(on_eos=True, on_player_eos=True)

    def test_pause_resume(self):
        """A stream can be paused. After that play will resume where paused."""
        mock_source = self.create_mock_source(self.audio_format_1, None)
        self.audio_player.queue(mock_source)
        self.audio_player.play()
        self.assert_driver_player_created_for(self.audio_player, mock_source)
        self.assert_driver_player_started()
        self.assert_now_playing(self.audio_player, mock_source)

        self.reset_mocks()
        self.pretend_player_at_time(self.audio_player, 0.5)
        self.audio_player.pause()
        self.assert_driver_player_stopped()
        self.assert_driver_player_not_destroyed()

        self.reset_mocks()
        self.audio_player.play()
        self.assertGreaterEqual(self.audio_player.time, 0.5)
        self.assertAlmostEqual(
            self.audio_player.time, 0.5, delta=0.01,
            msg='Player time should have advanced during pause'
        )
        self.assert_driver_player_started()
        self.assert_no_new_driver_player_created()
        self.assert_now_playing(self.audio_player, mock_source)

    def test_delete(self):
        """Test clean up of the player when delete() is called."""
        mock_source1 = self.create_mock_source(self.audio_format_1, None)
        mock_source2 = self.create_mock_source(self.audio_format_2, None)
        mock_source3 = self.create_mock_source(self.audio_format_3, None)

        self.audio_player.queue(mock_source1)
        self.audio_player.queue(mock_source2)
        self.audio_player.queue(mock_source3)
        self.assert_not_playing_yet(self.audio_player, mock_source1)

        self.audio_player.play()
        self.assert_driver_player_created_for(self.audio_player, mock_source1)
        self.assert_driver_player_started()

        self.reset_mocks()
        self.pretend_player_at_time(self.audio_player, 1.)
        self.audio_player.delete()
        self.assert_driver_player_destroyed()

    def test_empty_player(self):
        """A player without queued sources should not start a driver player and should not raise
        exceptions"""
        self.assert_not_playing_yet(self.audio_player, None)

        self.reset_mocks()
        self.audio_player.play()
        self.assert_no_new_driver_player_created()

        self.reset_mocks()
        self.audio_player.pause()
        self.assert_no_new_driver_player_created()
        self.assert_driver_player_not_destroyed()

        self.reset_mocks()
        self.audio_player.next_source()
        self.assert_no_new_driver_player_created()
        self.assert_driver_player_not_destroyed()

        self.reset_mocks()
        self.audio_player.seek(0.8)
        self.assert_no_new_driver_player_created()
        self.assert_driver_player_not_destroyed()

        self.audio_player.delete()

    def test_set_player_properties_before_playing(self):
        """When setting player properties before a driver specific player is
        created, these settings should be propagated after creating the
        player.
        """
        mock_source1 = self.create_mock_source(self.audio_format_1, None)
        mock_source2 = self.create_mock_source(self.audio_format_2, None)
        self.audio_player.queue(mock_source1)
        self.audio_player.queue(mock_source2)
        self.assert_not_playing_yet(self.audio_player, mock_source1)

        self.reset_mocks()
        self.audio_player.volume = 10.
        self.audio_player.min_distance = 2.
        self.audio_player.max_distance = 3.
        self.audio_player.position = (4, 4, 4)
        self.audio_player.pitch = 5.0
        self.audio_player.cone_orientation = (6, 6, 6)
        self.audio_player.cone_inner_angle = 7.
        self.audio_player.cone_outer_angle = 8.
        self.audio_player.cone_outer_gain = 9.

        def assert_properties_set():
            self.mock_audio_driver_player.set_volume.assert_called_once_with(10.)
            self.mock_audio_driver_player.set_min_distance.assert_called_once_with(2.)
            self.mock_audio_driver_player.set_max_distance.assert_called_once_with(3.)
            self.mock_audio_driver_player.set_position.assert_called_once_with((4, 4, 4))
            self.mock_audio_driver_player.set_pitch.assert_called_once_with(5.)
            self.mock_audio_driver_player.set_cone_orientation.assert_called_once_with((6, 6, 6))
            self.mock_audio_driver_player.set_cone_inner_angle.assert_called_once_with(7.)
            self.mock_audio_driver_player.set_cone_outer_angle.assert_called_once_with(8.)
            self.mock_audio_driver_player.set_cone_outer_gain.assert_called_once_with(9.)

        self.reset_mocks()
        self.audio_player.play()
        self.assert_driver_player_created_for(self.audio_player, mock_source1)
        self.assert_now_playing(self.audio_player, mock_source1)
        assert_properties_set()

        self.reset_mocks()
        self.audio_player.next_source()
        self.assert_driver_player_destroyed()
        self.assert_driver_player_created_for(self.audio_player, mock_source2)
        assert_properties_set()

    def test_set_player_properties_while_playing(self):
        """When setting player properties while playing, the properties should
        be propagated to the driver specific player right away."""
        mock_source1 = self.create_mock_source(self.audio_format_1, None)
        mock_source2 = self.create_mock_source(self.audio_format_2, None)
        self.audio_player.queue(mock_source1)
        self.audio_player.queue(mock_source2)
        self.assert_not_playing_yet(self.audio_player, mock_source1)

        self.reset_mocks()
        self.audio_player.play()
        self.assert_driver_player_created_for(self.audio_player, mock_source1)
        self.assert_now_playing(self.audio_player, mock_source1)

        self.reset_mocks()
        self.audio_player.volume = 10.
        self.mock_audio_driver_player.set_volume.assert_called_once_with(10.)

        self.reset_mocks()
        self.audio_player.min_distance = 2.
        self.mock_audio_driver_player.set_min_distance.assert_called_once_with(2.)

        self.reset_mocks()
        self.audio_player.max_distance = 3.
        self.mock_audio_driver_player.set_max_distance.assert_called_once_with(3.)

        self.reset_mocks()
        self.audio_player.position = (4, 4, 4)
        self.mock_audio_driver_player.set_position.assert_called_once_with((4, 4, 4))

        self.reset_mocks()
        self.audio_player.pitch = 5.0
        self.mock_audio_driver_player.set_pitch.assert_called_once_with(5.)

        self.reset_mocks()
        self.audio_player.cone_orientation = (6, 6, 6)
        self.mock_audio_driver_player.set_cone_orientation.assert_called_once_with((6, 6, 6))

        self.reset_mocks()
        self.audio_player.cone_inner_angle = 7.
        self.mock_audio_driver_player.set_cone_inner_angle.assert_called_once_with(7.)

        self.reset_mocks()
        self.audio_player.cone_outer_angle = 8.
        self.mock_audio_driver_player.set_cone_outer_angle.assert_called_once_with(8.)

        self.reset_mocks()
        self.audio_player.cone_outer_gain = 9.
        self.mock_audio_driver_player.set_cone_outer_gain.assert_called_once_with(9.)

        self.reset_mocks()
        self.audio_player.next_source()
        self.assert_driver_player_destroyed()
        self.assert_driver_player_created_for(self.audio_player, mock_source2)
        self.mock_audio_driver_player.set_volume.assert_called_once_with(10.)
        self.mock_audio_driver_player.set_min_distance.assert_called_once_with(2.)
        self.mock_audio_driver_player.set_max_distance.assert_called_once_with(3.)
        self.mock_audio_driver_player.set_position.assert_called_once_with((4, 4, 4))
        self.mock_audio_driver_player.set_pitch.assert_called_once_with(5.)
        self.mock_audio_driver_player.set_cone_orientation.assert_called_once_with((6, 6, 6))
        self.mock_audio_driver_player.set_cone_inner_angle.assert_called_once_with(7.)
        self.mock_audio_driver_player.set_cone_outer_angle.assert_called_once_with(8.)
        self.mock_audio_driver_player.set_cone_outer_gain.assert_called_once_with(9.)

    def test_seek(self):
        """Test seeking to a specific time in the current source."""
        mock_source = self.create_mock_source(self.audio_format_1, None)
        self.audio_player.queue(mock_source)
        self.assert_not_playing_yet(self.audio_player, mock_source)

        self.reset_mocks()
        mock_source.reset_mock()
        self.audio_player.seek(0.7)
        self.assert_source_seek(mock_source, 0.7)

        self.reset_mocks()
        mock_source.reset_mock()
        self.audio_player.play()
        self.assert_driver_player_created_for(self.audio_player, mock_source)
        self.assert_now_playing(self.audio_player, mock_source)

        self.reset_mocks()
        mock_source.reset_mock()
        self.audio_player.seek(0.2)
        self.assert_source_seek(mock_source, 0.2)
        # Clear buffers for immediate result
        self.assert_driver_player_cleared()

    def test_video_queue_and_play(self):
        """Sources can also include video. Instead of using a player to
        continuously play the video, a texture is updated based on the
        video packet timestamp."""
        mock_source = self.create_mock_source(self.audio_format_1, self.video_format_1)
        self.set_video_data_for_mock_source(mock_source, [(0.2, 'a')])
        self.video_player.queue(mock_source)
        self.assert_not_playing_yet(self.video_player, mock_source)

        self.reset_mocks()
        self.video_player.play()
        self.assert_driver_player_created_for(self.video_player, mock_source)
        self.assert_driver_player_started()
        self.assert_now_playing(self.video_player, mock_source)
        self.assert_new_texture_created(self.video_format_1)
        self.assert_update_texture_scheduled()

        self.reset_mocks()
        self.pretend_player_at_time(self.video_player, 0.2)
        self.video_player.update_texture()
        self.assert_texture_updated('a')
        self.assertIs(self.video_player.texture, self.mock_texture)

    def test_video_seek(self):
        """Sources with video can also be seeked. It's the Source
        responsibility to present the Player with audio and video at the
        correct time."""
        mock_source = self.create_mock_source(self.audio_format_1, self.video_format_1)
        self.set_video_data_for_mock_source(mock_source, [(0.0, 'a'), (0.1, 'b'), (0.2, 'c'),
                                                          (0.3, 'd'), (0.4, 'e'), (0.5, 'f')])
        self.video_player.queue(mock_source)
        self.video_player.play()
        self.assert_new_texture_created(self.video_format_1)
        self.assert_update_texture_scheduled()

        self.reset_mocks()
        self.pretend_player_at_time(self.video_player, 0.0)
        self.video_player.update_texture()
        self.assert_texture_updated('a')

        self.reset_mocks()
        self.video_player.seek(0.3)
        self.assert_source_seek(mock_source, 0.3)
        self.assert_no_new_texture_created()
        self.assert_texture_updated('d')

        self.reset_mocks()
        self.pretend_player_at_time(self.video_player, 0.4)
        self.video_player.update_texture()
        self.assert_texture_updated('e')

    def test_video_frame_rate(self):
        """Videos texture are scheduled according to the video packet
        timestamp."""
        mock_source1 = self.create_mock_source(self.audio_format_1, self.video_format_1)
        mock_source2 = self.create_mock_source(self.audio_format_1, self.video_format_2)
        for mock_source in (mock_source1, mock_source2):
            self.set_video_data_for_mock_source(
                mock_source,
                [(0.0, 'a'), (0.1, 'b'), (0.2, 'c'),
                 (0.3, 'd'), (0.4, 'e'), (0.5, 'f')]
            )

        self.video_player.queue(mock_source1)
        self.video_player.queue(mock_source2)

        self.video_player.play()
        self.assert_new_texture_created(self.video_format_1)
        self.assert_update_texture_scheduled()

        self.reset_mocks()
        self.video_player.next_source()
        self.assert_new_texture_created(self.video_format_2)
        self.assert_update_texture_unscheduled()
        # schedule_once called twice:
        #   - Once for seeking back to 0 the previous source in next_source()
        #   - Once for scheduling the next source update_texture
        assert self.mock_clock.schedule_once.call_count == 2
        self.mock_clock.schedule_once.assert_called_with(self.video_player.update_texture, 0)

    def test_video_seek_next_frame(self):
        """It is possible to jump directly to the next frame of video and adjust the audio player
        accordingly."""
        mock_source = self.create_mock_source(self.audio_format_1, self.video_format_1)
        self.set_video_data_for_mock_source(mock_source, [(0.0, 'a'), (0.2, 'b')])
        self.video_player.queue(mock_source)
        self.video_player.play()
        self.assert_new_texture_created(self.video_format_1)
        self.assert_update_texture_scheduled()

        self.reset_mocks()
        self.pretend_player_at_time(self.video_player, 0.0)
        self.video_player.update_texture()
        self.assert_texture_updated('a')

        self.reset_mocks()
        self.video_player.seek_next_frame()
        self.assert_source_seek(mock_source, 0.2)
        self.assert_texture_updated('b')

    def test_video_runs_out_of_frames(self):
        """When the video runs out of frames, it stops updating the texture. The audio player is
        responsible for triggering eos."""
        mock_source = self.create_mock_source(self.audio_format_1, self.video_format_1)
        self.set_video_data_for_mock_source(mock_source, [(0.0, 'a'), (0.1, 'b')])
        self.video_player.queue(mock_source)
        self.video_player.play()
        self.assert_new_texture_created(self.video_format_1)
        self.assert_update_texture_scheduled()

        self.reset_mocks()
        self.pretend_player_at_time(self.video_player, 0.0)
        self.video_player.update_texture()
        self.assert_texture_updated('a')

        self.reset_mocks()
        self.pretend_player_at_time(self.video_player, 0.1)
        self.video_player.update_texture()
        self.assert_texture_updated('b')

        self.reset_mocks()
        self.pretend_player_at_time(self.video_player, 0.2)
        self.video_player.update_texture()
        self.assert_texture_not_updated()

        self.reset_mocks()
        self.video_player.seek_next_frame()
        self.assert_texture_not_updated()

    def test_video_finished_dispatches_eos_when_audio_driver_is_inactive(self):
        """A lost audio device must not prevent a video stream from ending."""
        mock_source = self.create_mock_source(self.audio_format_1, self.video_format_1)
        self.video_player.queue(mock_source)
        self.video_player.play()
        self.mock_audio_driver_player.can_dispatch_eos = False
        self.video_player.dispatch_event = MagicMock()

        self.video_player._video_finished(0)

        self.video_player.dispatch_event.assert_called_once_with('on_eos')

    def test_video_finished_waits_for_source_duration_when_audio_driver_is_inactive(self):
        """A temporary audio outage cannot truncate a source with a longer duration."""
        mock_source = self.create_mock_source(self.audio_format_1, self.video_format_1)
        type(mock_source.get_queue_source.return_value).duration = mock.PropertyMock(return_value=10.)
        self.video_player.queue(mock_source)
        self.video_player.play()
        self.video_player._timer.set_time(3.)
        self.mock_audio_driver_player.can_dispatch_eos = False
        self.video_player.dispatch_event = MagicMock()

        with mock.patch.object(self.video_player._timer, 'get_time', return_value=3.):
            self.video_player._video_finished(0)

        callback, delay = self.mock_clock.schedule_once.call_args.args
        self.assertEqual(callback, self.video_player._video_finished)
        self.assertAlmostEqual(delay, 7., places=2)
        self.video_player.dispatch_event.assert_not_called()

    def test_video_without_audio(self):
        """It is possible to have videos without audio streams."""
        mock_source = self.create_mock_source(None, self.video_format_1)
        self.video_player.queue(mock_source)
        self.video_player.play()
        self.assert_new_texture_created(self.video_format_1)
        self.assert_update_texture_scheduled()
        self.assert_no_new_driver_player_created()

    def test_audio_source_with_silent_driver(self):
        """An audio source with a silent driver."""
        mock_source = self.create_mock_source(self.audio_format_3, None)
        self.mock_get_audio_driver.return_value = None
        self.audio_player.queue(mock_source)
        self.audio_player.play()


class GaplessAudioPlayerTestCase(unittest.TestCase):
    def setUp(self):
        self._player_case = PlayerTestCase()
        self._player_case.setUp()
        self.mock_audio_driver = self._player_case.mock_audio_driver
        self.audio_format_1 = self._player_case.audio_format_1
        self.audio_player = GaplessAudioPlayer()
        self.mock_gapless_driver_player = self.mock_audio_driver.create_gapless_audio_player.return_value

    def tearDown(self):
        self._player_case.tearDown()

    def create_mock_source(self, *args):
        return self._player_case.create_mock_source(*args)

    def test_uses_gapless_driver_player_and_prequeues_sources(self):
        source1 = self.create_mock_source(self.audio_format_1, None)
        source2 = self.create_mock_source(self.audio_format_1, None)
        self.audio_player.queue([source1, source2])

        self.audio_player.play()

        self.mock_audio_driver.create_gapless_audio_player.assert_called_once_with(
            source1.get_queue_source.return_value, self.audio_player)
        self.mock_gapless_driver_player.queue.assert_called_once_with(source2.get_queue_source.return_value)
        self.mock_gapless_driver_player.prefill_audio.assert_called_once_with()
        self.mock_gapless_driver_player.play.assert_called_once_with()
        self.assertIs(self.audio_player.source, source1.get_queue_source.return_value)

    def test_source_boundary_advances_without_resetting_backend_queue(self):
        source1 = self.create_mock_source(self.audio_format_1, None)
        source2 = self.create_mock_source(self.audio_format_1, None)
        self.audio_player.queue([source1, source2])
        self.audio_player.play()
        self.mock_gapless_driver_player.reset_mock()

        self.audio_player.on_gapless_source_eos()

        self.assertIs(self.audio_player.source, source2.get_queue_source.return_value)
        self.mock_gapless_driver_player.reset_queue.assert_not_called()
        self.mock_gapless_driver_player.clear.assert_not_called()

    def test_stop_clears_gapless_queue(self):
        source1 = self.create_mock_source(self.audio_format_1, None)
        source2 = self.create_mock_source(self.audio_format_1, None)
        self.audio_player.queue([source1, source2])
        self.audio_player.play()
        self.mock_gapless_driver_player.reset_mock()

        self.audio_player.stop()

        self.mock_gapless_driver_player.stop.assert_called_once_with()
        self.mock_gapless_driver_player.clear.assert_called_once_with()
        self.assertFalse(self.audio_player._sources)
        self.assertIsNone(self.audio_player.source)

    def test_rejects_drivers_without_native_gapless_support(self):
        source = self.create_mock_source(self.audio_format_1, None)
        self.mock_audio_driver.create_gapless_audio_player.return_value = None
        self.audio_player.queue(source)

        with self.assertRaises(MediaException):
            self.audio_player.play()


class SourcePlayTestCase(unittest.TestCase):
    def test_eos_releases_fire_and_forget_player(self):
        """A real AudioPlayer releases its EOS callback and is collectable after EOS."""
        source = SeekableSource()
        source.video_format = VideoFormat(1, 1)
        player = source.play()

        player_ref = weakref.ref(player)
        self.assertIn(player, Source._players)

        player.next_source()

        self.assertNotIn(player, Source._players)
        self.assertFalse(any('on_player_eos' in handlers for handlers in player._event_stack))

        del player
        gc.collect()
        self.assertIsNone(player_ref())

    def test_overriding_eos_handler_does_not_prevent_cleanup(self):
        """Ensure user setting an EOS callback cannot replace cleanup."""
        source = SeekableSource()
        source.video_format = VideoFormat(1, 1)
        player = source.play()
        eos_callbacks = []

        def on_player_eos():
            eos_callbacks.append(True)

        player.on_player_eos = on_player_eos
        player_ref = weakref.ref(player)
        player.next_source()

        self.assertEqual(eos_callbacks, [True])
        self.assertNotIn(player, Source._players)
        self.assertFalse(any('on_player_eos' in handlers for handlers in player._event_stack))

        del player
        gc.collect()
        self.assertIsNone(player_ref())

    def test_handling_eos_event_does_not_prevent_cleanup(self):
        """Ensure an event handler cannot intercept fire-and-forget cleanup."""
        source = SeekableSource()
        source.video_format = VideoFormat(1, 1)
        player = source.play()
        eos_callbacks = []

        def on_player_eos():
            eos_callbacks.append(True)
            return pyglet.event.EVENT_HANDLED

        player.push_handlers(on_player_eos=on_player_eos)
        player_ref = weakref.ref(player)
        player.next_source()

        self.assertEqual(eos_callbacks, [True])
        self.assertNotIn(player, Source._players)

        del player
        gc.collect()
        self.assertIsNone(player_ref())


class PlayerGroupTestCase(unittest.TestCase):
    def create_mock_player(self, has_audio=True):
        player = mock.MagicMock()
        if has_audio:
            audio_player = mock.PropertyMock(return_value=mock.MagicMock())
        else:
            audio_player = mock.PropertyMock(return_value=None)
        type(player)._audio_player = audio_player
        return player

    def assert_players_started(self, *players):
        for player in players:
            player.play.assert_called_once_with()

    def assert_audio_players_started(self, *players):
        # Find the one player that was used to start the group,
        # the rest should not be used
        call_args = None
        audio_players = []
        for player in players:
            audio_player = player._audio_player
            audio_players.append(audio_player)
            if call_args is not None:
                self.assertFalse(audio_player._play_group.called, msg='Only one player should be used to start the group')
            elif audio_player._play_group.called:
                call_args = audio_player._play_group.call_args

        self.assertIsNotNone(call_args, msg='No player was used to start all audio players.')
        started_players = call_args[0][0]
        self.assertCountEqual(started_players, audio_players, msg='Not all players with audio players were started')

    def assert_players_stopped(self, *players):
        for player in players:
            player.pause.assert_called_once_with()

    def assert_audio_players_stopped(self, *players):
        # Find the one player that was used to start the group,
        # the rest should not be used
        call_args = None
        audio_players = []
        for player in players:
            audio_player = player._audio_player
            audio_players.append(audio_player)
            if call_args is not None:
                self.assertFalse(audio_player._stop_group.called,
                                 msg='Only one player should be used to stop the group')
            elif audio_player._stop_group.called:
                call_args = audio_player._stop_group.call_args

        self.assertIsNotNone(call_args,
                             msg='No player was used to stop all audio players.')
        stopped_players = call_args[0][0]
        self.assertCountEqual(stopped_players, audio_players,
                              msg='Not all players with audio players were stopped')

    def reset_mocks(self, *mocks):
        for m in mocks:
            m.reset_mock()

    def test_empty_group(self):
        """Just check nothing explodes on an empty group."""
        group = PlayerGroup([])
        group.play()
        group.pause()

    def test_only_with_audio(self):
        """Test a group containing only players with audio."""
        players = [self.create_mock_player(has_audio=True) for _ in range(10)]
        group = PlayerGroup(players)

        group.play()
        self.assert_audio_players_started(*players)
        self.assert_players_started(*players)
        self.reset_mocks(*players)

        group.pause()
        self.assert_audio_players_stopped(*players)
        self.assert_players_stopped(*players)

    def test_only_without_audio(self):
        """Test a group containing only players without audio."""
        players = [self.create_mock_player(has_audio=False) for _ in range(10)]
        group = PlayerGroup(players)

        group.play()
        self.assert_players_started(*players)
        self.reset_mocks(*players)

        group.pause()
        self.assert_players_stopped(*players)

    def test_mixed_players(self):
        """Test a group containing both players with audio and players without audio."""
        players_with_audio = [self.create_mock_player(has_audio=True) for _ in range(10)]
        players_without_audio = [self.create_mock_player(has_audio=False) for _ in range(10)]
        players = players_with_audio + players_without_audio
        random.shuffle(players)
        group = PlayerGroup(players)

        group.play()
        self.assert_audio_players_started(*players_with_audio)
        self.assert_players_started(*players)
        self.reset_mocks(*players)

        group.pause()
        self.assert_audio_players_stopped(*players_with_audio)
        self.assert_players_stopped(*players)
