"""High-level sound and video player."""
from __future__ import annotations

import time
from collections import deque
from typing import TYPE_CHECKING, Generator, Iterable, Iterator

import pyglet
from pyglet.media.codecs.base import LoopingSource, Source, StreamingSource
from pyglet.media.drivers import get_audio_driver
from pyglet.media.exceptions import MediaException
from pyglet.util import debug_print

_debug = debug_print('debug_media')

if TYPE_CHECKING:
    from pyglet.graphics.draw import Batch
    from pyglet.graphics import Texture
    from pyglet.media.drivers.base import AbstractAudioPlayer, GaplessAudioPlayerBase


class PlaybackTimer:
    """Playback Timer.

    This is a simple timer object which tracks the time elapsed. It can be
    paused and reset.
    """
    _elapsed: float
    _started_at: float | None

    def __init__(self) -> None:
        self._elapsed = 0.0
        self._started_at = None

    def start(self) -> None:
        """Start the timer."""
        if self._started_at is None:
            self._started_at = time.perf_counter()

    def pause(self) -> None:
        """Pause the timer."""
        self._elapsed = self.get_time()
        self._started_at = None

    def reset(self) -> None:
        """Reset the timer to 0."""
        self._elapsed = 0.0
        if self._started_at is not None:
            self._started_at = time.perf_counter()

    def get_time(self) -> float:
        """Get the elapsed time."""
        if self._started_at is None:
            return self._elapsed

        return time.perf_counter() - self._started_at + self._elapsed

    def set_time(self, value: float) -> None:
        """Manually set the elapsed time.

        Args:
            value (float): the new elapsed time value
        """
        self.reset()
        self._elapsed = value


class AudioPlayer(pyglet.event.EventDispatcher):
    """High-level sound player."""

    # Specialisation attributes, preserved between audio players
    _volume = 1.0
    _min_distance = 1.0
    _max_distance = 100000000.0

    _position: tuple[float, float, float] = (0, 0, 0)
    _pitch = 1.0

    _cone_orientation: tuple[float, float, float] = (0, 0, 1)
    _cone_inner_angle = 360.0
    _cone_outer_angle = 360.0
    _cone_outer_gain = 1.0

    _source: Source | None
    _audio_player: AbstractAudioPlayer | None
    _playlists: deque[Iterator[Source]]

    def __init__(self) -> None:
        """Initialize the Player with a MasterClock."""
        self._source = None
        self._playlists = deque()
        self._audio_player = None

        # Desired play state (not an indication of actual state).
        self._playing = False

        self.last_seek_time = 0.0

        self._timer = PlaybackTimer()
        #: Loop the current source indefinitely or until
        #: :meth:`~Player.next_source` is called. Defaults to ``False``.
        #:
        #: :type: bool
        #:
        #: .. versionadded:: 1.4
        self.loop = False

    def __del__(self) -> None:
        """Release the Player resources."""
        self.delete()

    def queue(self, source: Source | Iterable[Source]) -> None:
        """Queue the source on this player.

        If the player has no source, the player will start to play immediately
        or pause depending on its :attr:`.playing` attribute.
        """
        if isinstance(source, Source):
            source = _one_item_playlist(source)
        else:
            try:
                source = iter(source)
            except TypeError:
                raise TypeError(f"source must be either a Source or an iterable. Received type {type(source)}")
        self._playlists.append(source)

        if self.source is None:
            self._set_source(next(self._playlists[0]))
            if self._audio_player is not None:
                assert self._source is not None
                self._audio_player.set_source(self._source)

        self._set_playing(self._playing)

    def _set_source(self, new_source: Source | None) -> None:
        if new_source is None:
            self._source = None
        else:
            self._source = new_source.get_queue_source()

    def _check_resource_reuse(self, old_source: Source | None) -> None:
        """Determine if a resource can be re-used based on the old source."""
        if self._audio_player is not None:
            assert self._source is not None
            assert old_source is not None
            # If current source format properties match the old source, then the resource can be re-used.
            if self._source.audio_format == old_source.audio_format:
                self._audio_player.set_source(self._source)
            else:
                # Delete the resource so a matching resource can be created.
                self._audio_player.delete()
                self._audio_player = None

    def _create_player_resources(self, starting: bool) -> None:
        """Creates driver resources for the particular format."""
        if self._source.audio_format is not None:
            if was_created := self._audio_player is None:
                self._create_audio_player()
            if self._audio_player is not None and (was_created or starting):
                self._audio_player.prefill_audio()

    def _start_player_resources(self) -> None:
        """Start any driver related resources required for playback."""
        if self._audio_player is not None:
            self._audio_player.play()

    def _stop_player_resources(self) -> None:
        """Stop any driver related resources required for playback."""
        if self._audio_player is not None:
            self._audio_player.stop()

    def _seek_player_resources(self) -> None:
        if self._audio_player is not None:
            # XXX: According to docstring in AbstractAudioPlayer this cannot
            # be called when the player is not stopped
            self._audio_player.clear()

    def _set_playing(self, playing: bool) -> None:
        # stopping = self._playing and not playing
        starting = not self._playing and playing

        self._playing = playing
        source = self.source

        if playing and source:
            self._create_player_resources(starting)
            self._start_player_resources()
            self._timer.start()

            # If the driver is silent, it will not create any players, dispatch an end event.
            if self._audio_player is None and source.video_format is None and source.duration is not None:
                pyglet.clock.schedule_once(lambda dt: self.dispatch_event("on_eos"), source.duration)
        else:
            self._stop_player_resources()
            self._timer.pause()

    @property
    def playing(self) -> bool:
        """The current playing state.

        The *playing* property is irrespective of whether there is
        actually a source to play. If *playing* is ``True`` and a source is
        queued, it will begin to play immediately. If *playing* is ``False``,
        it is implied that the player is paused. There is no other possible
        state.
        """
        return self._playing

    def play(self) -> None:
        """Begin playing the current source.

        This has no effect if the player is already playing.
        """
        self._set_playing(True)

    def pause(self) -> None:
        """Pause playback of the current source.

        This has no effect if the player is already paused.
        """
        self._set_playing(False)

    def stop(self) -> None:
        """Stop playback and discard the current source and queued sources."""
        self._set_playing(False)
        self._timer.reset()
        self.last_seek_time = 0.0
        self._playlists.clear()
        if self._source:
            self._source.is_player_source = False
        if self._audio_player is not None:
            self._audio_player.clear()
        self._source = None

    def delete(self) -> None:
        """Release the resources acquired by this player.

        The internal audio player and the texture will be deleted.
        """
        if self._source:
            self.source.is_player_source = False
        if self._audio_player is not None:
            self._audio_player.delete()
            self._audio_player = None

    def next_source(self) -> None:
        """Move immediately to the next source in the current playlist.

        If the playlist is empty, discard it and check if another playlist
        is queued. There may be a gap in playback while the audio buffer
        is refilled.
        """
        was_playing = self._playing
        self.pause()

        self._timer.reset()
        self.last_seek_time = 0.0

        if self._source:
            self.seek(0.0)
            self.source.is_player_source = False

        playlists = self._playlists
        if not playlists:
            return

        try:
            new_source = next(playlists[0])
        except StopIteration:
            playlists.popleft()
            if not playlists:
                new_source = None
            else:
                # Could someone queue an iterator which is empty??
                new_source = next(playlists[0])

        if new_source is None:
            self._source = None
            self.delete()
            try:
                self.dispatch_event('on_player_eos')
            finally:
                self._on_player_eos_cleanup()
        else:
            # Keeping a strong reference to old source directly as `_audio_player` only has
            # a weakref and still accesses it in `set_source`
            old_source = self._source
            self._set_source(new_source)

            self._check_resource_reuse(old_source)

            del old_source

            self._set_playing(was_playing)
            self.dispatch_event('on_player_next_source')

    def seek(self, timestamp: float) -> None:
        """Seek for playback to the indicated timestamp on the current source.

        Timestamp is expressed in seconds. If the timestamp is outside the
        duration of the source, it will be clamped to the end.
        """
        playing = self._playing
        if playing:
            self.pause()
        if self.source is None:
            return

        timestamp = max(timestamp, 0.0)
        if self._source.duration is not None:
            # TODO: If the duration is reported as None and the source clamps anyways,
            # this will have pretty bad effects.
            # Maybe have seek methods return the timestamp they actually seeked to
            timestamp = min(timestamp, self._source.duration)

        self._timer.set_time(timestamp)
        self._source.seek(timestamp)
        self.last_seek_time = timestamp

        self._seek_player_resources()

        self._set_playing(playing)

    def set_loop_count(self, loop_count: int) -> None:
        """Set the remaining repeats for the current :class:`LoopingSource`.

        A loop count is the number of additional passes through its loop
        region.  ``-1`` loops indefinitely and ``0`` continues into the
        outro when the current pass reaches its end.

        Raises:
            ValueError: If the current source does not define loop points.
        """
        if not isinstance(self._source, LoopingSource):
            raise ValueError("The current source is not a LoopingSource.")
        self._source.set_loop_count(loop_count)

    def _create_audio_player(self) -> None:
        assert not self._audio_player
        assert self.source

        source = self.source
        audio_driver = get_audio_driver()
        if audio_driver is None:
            # Failed to find a valid audio driver
            return

        self._audio_player = audio_driver.create_audio_player(source, self)

        # Set the audio player attributes
        for attr in (
            'volume',
            'min_distance',
            'max_distance',
            'position',
            'pitch',
            'cone_orientation',
            'cone_inner_angle',
            'cone_outer_angle',
            'cone_outer_gain',
        ):
            value = getattr(self, attr)
            setattr(self, attr, value)

    @property
    def source(self) -> Source | None:
        """Read-only. The current :class:`Source`, or ``None``."""
        return self._source

    @property
    def time(self) -> float:
        """Read-only. Current playback time of the current source.

        The playback time is a float expressed in seconds, with 0.0 being the
        beginning of the media. The playback time returned represents the
        player master clock time which is used to synchronize both the audio
        and the video.
        """
        return self._timer.get_time()

    @property
    def volume(self) -> float:
        """The volume level of sound playback.

        The nominal level is 1.0, and 0.0 is silence. The volume level is
        affected by the distance from the listener (if positioned).
        """
        return self._volume

    @volume.setter
    def volume(self, value: float) -> None:
        self._volume = value
        if self._audio_player:
            self._audio_player.set_volume(value)

    @property
    def min_distance(self) -> float:
        """The distance beyond which the sound volume drops by half, and within which no attenuation is applied.

        The minimum distance controls how quickly a sound is attenuated as it
        moves away from the listener. The gain is clamped at the nominal value
        within the min distance. By default the value is 1.0.

        The unit defaults to meters, but can be modified with the listener
        properties.
        """
        return self._min_distance

    @min_distance.setter
    def min_distance(self, value: float) -> None:
        self._min_distance = value
        if self._audio_player:
            self._audio_player.set_min_distance(value)

    @property
    def max_distance(self) -> float:
        """The distance at which no further attenuation is applied.

        When the distance from the listener to the player is greater than this
        value, attenuation is calculated as if the distance were value. By
        default the maximum distance is infinity.

        The unit defaults to meters, but can be modified with the listener
        properties.
        """
        return self._max_distance

    @max_distance.setter
    def max_distance(self, value: float) -> None:
        self._max_distance = value
        if self._audio_player:
            self._audio_player.set_max_distance(value)

    @property
    def position(self) -> tuple[float, float, float]:
        """The position of the sound in 3D space.

        The position is given as a tuple of floats (x, y, z). The unit
        defaults to meters, but can be modified with the listener properties.
        """
        return self._position

    @position.setter
    def position(self, value: tuple[float, float, float]) -> None:
        self._position = value
        if self._audio_player:
            self._audio_player.set_position(value)

    @property
    def pitch(self) -> float:
        """The pitch shift to apply to the sound.

        The nominal pitch is 1.0. A pitch of 2.0 will sound one octave higher,
        and play twice as fast. A pitch of 0.5 will sound one octave lower, and
        play twice as slow. A pitch of 0.0 is not permitted.
        """
        return self._pitch

    @pitch.setter
    def pitch(self, value: float) -> None:
        self._pitch = value
        if self._audio_player:
            self._audio_player.set_pitch(value)

    @property
    def cone_orientation(self) -> tuple[float, float, float]:
        """The direction of the sound in 3D space.

        The direction is specified as a tuple of floats (x, y, z), and has no
        unit. The default direction is (0, 0, -1). Directional effects are only
        noticeable if the other cone properties are changed from their default
        values.
        """
        return self._cone_orientation

    @cone_orientation.setter
    def cone_orientation(self, value: tuple[float, float, float]) -> None:
        self._cone_orientation = value
        if self._audio_player:
            self._audio_player.set_cone_orientation(value)

    @property
    def cone_inner_angle(self) -> float:
        """The interior angle of the inner cone.

        The angle is given in degrees, and defaults to 360. When the listener
        is positioned within the volume defined by the inner cone, the sound is
        played at normal gain (see :attr:`volume`).
        """
        return self._cone_inner_angle

    @cone_inner_angle.setter
    def cone_inner_angle(self, value: float) -> None:
        self._cone_inner_angle = value
        if self._audio_player:
            self._audio_player.set_cone_inner_angle(value)

    @property
    def cone_outer_angle(self) -> float:
        """The interior angle of the outer cone.

        The angle is given in degrees, and defaults to 360. When the listener
        is positioned within the volume defined by the outer cone, but outside
        the volume defined by the inner cone, the gain applied is a smooth
        interpolation between :attr:`volume` and :attr:`cone_outer_gain`.
        """
        return self._cone_outer_angle

    @cone_outer_angle.setter
    def cone_outer_angle(self, value: float) -> None:
        self._cone_outer_angle = value
        if self._audio_player:
            self._audio_player.set_cone_outer_angle(value)

    @property
    def cone_outer_gain(self) -> float:
        """The gain applied outside the cone.

        When the listener is positioned outside the volume defined by the outer
        cone, this gain is applied instead of :attr:`volume`.
        """
        return self._cone_outer_gain

    @cone_outer_gain.setter
    def cone_outer_gain(self, value: float) -> None:
        self._cone_outer_gain = value
        if self._audio_player:
            self._audio_player.set_cone_outer_gain(value)

    # Events

    def on_player_eos(self):
        """The player ran out of sources. The playlist is empty."""
        assert _debug('Player.on_player_eos')

    def _on_player_eos_cleanup(self) -> None:
        """Run private cleanup after the public player-EOS event."""
        if self in Source._players:  # noqa: SLF001
            Source._players.remove(self)  # noqa: SLF001

    def on_eos(self):
        """The current source ran out of data.

        The default behaviour is to advance to the next source in the
        playlist if the :attr:`.loop` attribute is set to ``False``.
        If :attr:`.loop` attribute is set to ``True``, the current source
        will start to play again until :meth:`next_source` is called or
        :attr:`.loop` is set to ``False``.
        """
        assert _debug('Player.on_eos')

        if self.loop:
            was_playing = self._playing
            self.pause()
            self._timer.reset()

            if self.source is not None:
                # Reset source to the beginning
                self.seek(0.0)
            self._set_playing(was_playing)

        else:
            self.next_source()

    def on_player_next_source(self):
        """The player starts to play the next queued source in the playlist.

        This is a useful event for adjusting the window size to the new
        source :class:`VideoFormat` for example.
        """

    def on_driver_reset(self):
        """The audio driver has been reset.

        By default, this will kill the current audio player, create a new one,
        and requeue the buffers. Any buffers that may have been queued in a
        player will be resubmitted. It will continue from the last buffers
        submitted, not played.
        """
        if self._audio_player is None:
            return

        self._audio_player.on_driver_reset()

        # Voice has been changed, will need to reset all options on the voice.
        for attr in (
            'volume',
            'min_distance',
            'max_distance',
            'position',
            'pitch',
            'cone_orientation',
            'cone_inner_angle',
            'cone_outer_angle',
            'cone_outer_gain',
        ):
            value = getattr(self, attr)
            setattr(self, attr, value)

        if self._playing:
            self._resume_after_driver_reset()

    def _resume_after_driver_reset(self) -> None:
        """Resume audio after a backend driver reset."""
        self._audio_player.play()


AudioPlayer.register_event_type('on_eos')
AudioPlayer.register_event_type('on_player_eos')
AudioPlayer.register_event_type('on_player_next_source')
AudioPlayer.register_event_type('on_driver_reset')


class GaplessAudioPlayer(AudioPlayer):
    """An audio-only player for continuous playback between sources.

    It prepares the next source before the current one ends, for example when
    playing an album or a continuous mix. The current :attr:`source` remains
    an individual source so the queue can still be inspected.

    All queued sources must have identical audio formats.
    """

    _audio_player: GaplessAudioPlayerBase | None
    _sources: deque[Source]

    def __init__(self) -> None:
        super().__init__()
        self._sources = deque()

    def queue(self, source: Source | Iterable[Source]) -> None:
        sources: Iterable[Source]
        if isinstance(source, Source):
            sources = (source,)
        else:
            try:
                sources = iter(source)
            except TypeError:
                raise TypeError(f"source must be either a Source or an iterable. Received type {type(source)}")

        for item in sources:
            queued_source = item.get_queue_source()
            assert queued_source is not None
            if queued_source.video_format is not None:
                raise MediaException('GaplessAudioPlayer only supports audio sources.')
            if queued_source.audio_format is None:
                raise MediaException('GaplessAudioPlayer requires a source with audio.')
            if self._sources and queued_source.audio_format != self._sources[0].audio_format:
                raise MediaException('GaplessAudioPlayer sources must share the same audio format.')

            self._sources.append(queued_source)
            if self._source is None:
                self._source = queued_source
                if self._audio_player is not None:
                    self._audio_player.reset_queue(self._sources)
            elif self._audio_player is not None:
                self._audio_player.queue(queued_source)

        if self._source is not None:
            self._set_playing(self._playing)

    def _create_audio_player(self) -> None:
        assert self._source is not None
        audio_driver = get_audio_driver()
        if audio_driver is None:
            return
        self._audio_player = audio_driver.create_gapless_audio_player(self._source, self)
        if self._audio_player is None:
            raise MediaException(
                f'{type(audio_driver).__name__} does not support native gapless playback.')
        for queued_source in list(self._sources)[1:]:
            self._audio_player.queue(queued_source)
        for attr in (
            'volume', 'min_distance', 'max_distance', 'position', 'pitch',
            'cone_orientation', 'cone_inner_angle', 'cone_outer_angle', 'cone_outer_gain',
        ):
            setattr(self, attr, getattr(self, attr))

    def next_source(self) -> None:
        """Skip to the next queued source.

        Explicit skips flush queued data; natural source transitions do not.
        """
        was_playing = self._playing
        self.pause()
        if self._sources:
            old_source = self._sources.popleft()
            old_source.seek(0.0)
            old_source.is_player_source = False
            if isinstance(old_source, StreamingSource):
                old_source.delete()
        self._timer.reset()
        self.last_seek_time = 0.0
        self._source = self._sources[0] if self._sources else None
        if self._source is None:
            self.delete()
            self.dispatch_event('on_player_eos')
            return
        if self._audio_player is not None:
            self._audio_player.reset_queue(self._sources)
        self._set_playing(was_playing)
        self.dispatch_event('on_player_next_source')

    def seek(self, timestamp: float) -> None:
        if self._source is None:
            return
        playing = self._playing
        if playing:
            self.pause()
        timestamp = max(0.0, timestamp)
        if self._source.duration is not None:
            timestamp = min(timestamp, self._source.duration)
        self._source.seek(timestamp)
        self._timer.set_time(timestamp)
        self.last_seek_time = timestamp
        if self._audio_player is not None:
            self._audio_player.reset_queue(self._sources)
        self._set_playing(playing)

    def on_gapless_source_eos(self) -> None:
        """Internal notification from a native gapless backend."""
        if not self._sources:
            return
        old_source = self._sources.popleft()
        old_source.is_player_source = False
        if isinstance(old_source, StreamingSource):
            old_source.delete()
        self._timer.reset()
        self.last_seek_time = 0.0
        self._source = self._sources[0] if self._sources else None
        self.dispatch_event('on_eos')
        if self._source is None:
            if self._audio_player is not None:
                self._audio_player.delete()
                self._audio_player = None
            self.dispatch_event('on_player_eos')
        else:
            self.dispatch_event('on_player_next_source')

    def on_eos(self) -> None:
        """A native backend has already advanced the queue for this EOS."""

    def stop(self) -> None:
        for source in self._sources:
            source.is_player_source = False
        super().stop()
        self._sources.clear()

    def delete(self) -> None:
        for source in self._sources:
            source.is_player_source = False
        self._sources.clear()
        super().delete()


GaplessAudioPlayer.register_event_type('on_gapless_source_eos')


def _one_item_playlist(source: Source) -> Generator[Source, None, None]:
    yield source


class VideoPlayer(AudioPlayer):
    """High-level sound and video player."""
    _sprite: pyglet.sprite.Sprite | None
    _texture: Texture | None
    _video_position: tuple[float, float, float]

    def __init__(self, batch: Batch | None = None) -> None:
        """Initialize the Video Player.

        Args:
            batch:
                An optional Batch to draw the video with. If no Batch is specified, the
                default batch will be used.
        """
        super().__init__()
        self._texture = None
        self._sprite = None
        self._video_position = (0, 0, 0)
        self._width = 0
        self._height = 0
        self.batch = batch or pyglet.graphics.get_default_batch()
        self._context = self.batch._context  # noqa: SLF001

        self._check_ffmpeg_availability()

    @staticmethod
    def _check_ffmpeg_availability() -> None:
        # Check if a source is FFmpeg instead?
        from pyglet.media import have_ffmpeg
        if not have_ffmpeg():
            raise MediaException("VideoPlayer requires FFmpeg to be installed.")

    def _resume_after_driver_reset(self) -> None:
        if self.source.video_format is None:
            super()._resume_after_driver_reset()
            return

        # The video clock continues while an audio device is absent. Discard
        # old queued audio and resume from that clock, rather than replaying
        # audio that belongs to already-shown frames.
        self.seek(self.time)

    @property
    def position(self) -> tuple[float, float, float]:
        """The position as ``(x, y, z)``. Assigning ``(x, y)`` preserves Z."""
        return self._video_position

    @position.setter
    def position(self, value: tuple[float, float] | tuple[float, float, float]) -> None:
        x, y, *z = value
        if z:
            self._video_position = x, y, z[0]
        else:
            self._video_position = x, y, self._video_position[2]
        if self._sprite:
            self._sprite.position = self._video_position

    @property
    def width(self) -> int:
        """Get the width of the video player."""
        return self._width

    @width.setter
    def width(self, width: int) -> None:
        self._width = width
        if self._sprite:
            self._sprite.width = width

    @property
    def height(self) -> int:
        """Get the height of the video player."""
        return self._height

    @height.setter
    def height(self, height: int) -> None:
        self._height = height
        if self._sprite:
            self._sprite.height = height

    def _seek_player_resources(self) -> None:
        super()._seek_player_resources()
        if self.source.video_format is not None:
            self.update_texture()
            pyglet.clock.unschedule(self.update_texture)

    def _check_resource_reuse(self, old_source: Source | None) -> None:
        super()._check_resource_reuse(old_source)
        assert old_source is not None
        if self._source.video_format != old_source.video_format:
            pyglet.clock.unschedule(self.update_texture)
            self._texture = None
            self._sprite = None

    def _create_player_resources(self, starting: bool) -> None:
        super()._create_player_resources(starting)
        if self._source.video_format is not None:
            if self._texture is None:
                with self._context:
                    self._create_texture()
                    self._create_sprite()

    def _create_texture(self) -> pyglet.graphics.Texture:
        video_format = self.source.video_format
        texture = pyglet.graphics.Texture.create(video_format.width, video_format.height)

        # Flip coordinates so output is correct orientation.
        texture = texture.get_transform(flip_y=True)
        self._texture = texture
        return texture

    def _create_sprite(self) -> None:
        if not self._sprite:
            assert self._texture is not None
            self._sprite = pyglet.sprite.Sprite(
                self._texture, x=self._video_position[0], y=self._video_position[1],
                z=self._video_position[2], batch=self.batch)

    def _start_player_resources(self) -> None:
        super()._start_player_resources()
        if self._source.video_format is not None:
            pyglet.clock.schedule_once(self.update_texture, 0)

    def _stop_player_resources(self) -> None:
        super()._stop_player_resources()
        pyglet.clock.unschedule(self.update_texture)

    def draw(self) -> None:
        assert pyglet.graphics.api.core.current_context == self._context, "Drawing in the wrong context."
        if self._source:
            self.batch.draw()

    def update_texture(self, dt: float | None = None) -> None:
        """Manually update the texture from the current source.

        This happens automatically, so you shouldn't need to call this method.

        Args:
            dt:
                The time elapsed since the last call to ``update_texture``.
        """
        source = self.source
        _time = self.time

        frame_rate = source.video_format.frame_rate
        assert frame_rate is not None
        frame_duration = 1 / frame_rate
        ts = source.get_next_video_timestamp()
        # Allow up to frame_duration difference
        while ts is not None and ts + frame_duration < _time:
            source.get_next_video_frame()  # Discard frame
            ts = source.get_next_video_timestamp()

        if ts is None:
            # No more video frames to show. End of video stream.
            pyglet.clock.schedule_once(self._video_finished, 0)
            return
        if ts > _time:
            # update_texture called too early (probably manually!)
            pyglet.clock.schedule_once(self.update_texture, ts - _time)
            return

        image = source.get_next_video_frame()
        if image is not None:
            with self._context:
                if self._texture is None:
                    self._create_texture()
                assert self._texture is not None
                self._texture.bind()
                self._texture.upload(image, 0, 0, 0)

        ts = source.get_next_video_timestamp()
        if ts is None:
            delay = frame_duration
        else:
            delay = ts - _time

        delay = max(0.0, delay)
        pyglet.clock.schedule_once(self.update_texture, delay)

    def _video_finished(self, _dt: float) -> None:
        # Audio normally owns EOS for a source containing both streams.
        # Some drivers (XAudio2) device loss leaves audio players alive to recover.
        # In this state, it cannot dispatch EOS. So the video controls the new EOS.
        if self._audio_player is None:
            self.dispatch_event("on_eos")
            return

        if not self._audio_player.can_dispatch_eos:
            # A video stream can run out of frames before the source's duration.
            duration = self.source.duration
            if duration is not None and self.time < duration:
                pyglet.clock.schedule_once(self._video_finished, duration - self.time)
            else:
                self.dispatch_event("on_eos")

    @property
    def texture(self) -> Texture | None:
        """Get the texture for the current video frame, if any.

        You should query this property every time you display a frame of video,
        as multiple textures might be used. This property will be ``None`` if
        the current Source does not contain video.
        """
        return self._texture

    def seek_next_frame(self) -> None:
        """Step forwards one video frame in the current source."""
        ts = self.source.get_next_video_timestamp()
        if ts is None:
            return
        self.seek(ts)

    def delete(self) -> None:
        super().delete()
        if self._texture is not None:
            self._texture = None
        if self._sprite is not None:
            self._sprite = None


class PlayerGroup:
    """Group of players that can be played and paused simultaneously.

    Create a player group for the given list of players.

    All players in the group must currently not belong to any other group.
    """

    def __init__(self, players: Iterable[AudioPlayer]) -> None:
        """Initialize the PlayerGroup with the players."""
        self.players = list(players)

    def play(self) -> None:
        """Begin playing all players in the group simultaneously."""
        audio_players = [p._audio_player for p in self.players if p._audio_player]
        if audio_players:
            audio_players[0]._play_group(audio_players)
        for player in self.players:
            player.play()

    def pause(self) -> None:
        """Pause all players in the group simultaneously."""
        audio_players = [p._audio_player for p in self.players if p._audio_player]
        if audio_players:
            audio_players[0]._stop_group(audio_players)
        for player in self.players:
            player.pause()


AudioPlayer.register_event_type('on_eos')
AudioPlayer.register_event_type('on_player_eos')
AudioPlayer.register_event_type('on_player_next_source')
AudioPlayer.register_event_type('on_driver_reset')
