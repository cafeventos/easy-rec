# Easy Rec: records NVDA and the microphone to WAV files.
# This file is covered by the GNU General Public License, version 2 or later.

"""The recording itself, which runs in its own thread."""

import contextlib
import os
import queue
import threading
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass

from . import alignment, wasapi
from .mixer import Track, TrackGroup, addClipped, monoToStereo
from .noise import NoiseReducer

SOURCE_NVDA = "nvda"
SOURCE_NVDA_MIC = "nvdaAndMic"
SOURCE_COMPUTER = "computer"
SOURCE_COMPUTER_MIC = "computerAndMic"

#: Quality of a CD, in 16 bits.
SAMPLE_RATE = 44100
#: Interval between readings, in seconds.
#: Windows keeps only 30 ms of the sound of a process, so what is not read before that is lost.
READ_INTERVAL = 0.005
#: Interval between deliveries of mixed sound to be written, in seconds.
MIX_INTERVAL = 0.05
#: Largest imprecision expected in the times of the blocks, in seconds.
#: The times of what the computer plays are precise. Those of a microphone depend on its driver.
COMPUTER_MAX_JUMP = 0.005
MICROPHONE_MAX_JUMP = 0.06
#: How long to wait for late sound before mixing it, in seconds.
MIX_DELAY = 0.1
#: Pause between the single beep and the recording when there is no countdown, so that the beep is not recorded.
BEEP_MARGIN = 0.6
#: How long after each beep its sound is analysed, in seconds. Has to include the whole excerpt that is analysed.
ANALYSIS_DELAY = 0.45
#: How long a beep usually takes to be heard, in seconds.
BEEP_LATENCY = 0.1
#: How long to wait for the analysis at the end of the countdown, in seconds.
ANALYSIS_TIMEOUT = 2
#: How long before the start of the recording the notice is given, in seconds.
NOTICE_MARGIN = 0.3
#: WAV files can't go over 4 GB. The recording ends by itself a little before that.
MAX_DATA_SIZE = 4_000_000_000


class NvdaCaptureError(Exception):
	"""Windows could not capture the sound of NVDA alone."""


class MicrophoneError(Exception):
	"""The microphone could not be opened."""


@dataclass(frozen=True)
class Options:
	source: str
	microphone: str
	channels: int
	countdown: int
	reduceNoise: bool
	path: str


class Recorder(threading.Thread):
	"""Records from L{start} to L{stop}.

	The callbacks are called from this thread.
	"""

	def __init__(
		self,
		options: Options,
		onBeep: Callable[[], None],
		onRecording: Callable[[], None],
		onFinished: Callable[[float, Exception | None], None],
	):
		"""
		@param onBeep: called for each second of the countdown. Must return immediately, or sound may be lost.
		@param onRecording: called shortly before the recording starts. Must return immediately as well.
		@param onFinished: called at the end with the recorded time in seconds and the error, if any.
			The time is 0 if nothing was recorded.
		"""
		super().__init__(name="easyRec.recorder", daemon=True)
		self._options = options
		self._onBeep = onBeep
		self._onRecording = onRecording
		self._onFinished = onFinished
		self._stopRequested = threading.Event()
		self._stopTime = 0.0
		self._duration = 0.0
		#: How many times Windows discarded sound because it was not read in time.
		self.lostBlocks = 0
		#: How many frames later the microphone hears what the computer plays. None if it doesn't hear it.
		self.microphoneDelay: int | None = None
		self._noiseReducer: NoiseReducer | None = None
		#: What the delay was based on, to investigate problems.
		self._measures: list[tuple[int, int, float]] = []
		self.delayMeasures: list[tuple[int, float]] = []

	def stop(self):
		"""Ends the recording, or cancels it if it is still in the countdown."""
		if not self._stopRequested.is_set():
			self._stopTime = wasapi.clock()
			self._stopRequested.set()

	def run(self):
		error = None
		try:
			with wasapi.comThread():
				self._record()
		except Exception as e:
			error = e
		self._onFinished(self._duration, error)

	def _openCaptures(self, captures: list[wasapi.Capture]):
		"""Opens the sources and adds them to the list, so that the caller can close them if one fails."""
		o = self._options
		if o.source in (SOURCE_NVDA, SOURCE_NVDA_MIC):
			try:
				captures.append(wasapi.Capture.fromProcess(os.getpid(), SAMPLE_RATE, o.channels))
			except (OSError, AttributeError) as e:
				raise NvdaCaptureError from e
		else:
			captures.append(wasapi.Capture.fromComputer(SAMPLE_RATE, o.channels))
		if o.source in (SOURCE_NVDA_MIC, SOURCE_COMPUTER_MIC):
			try:
				captures.append(wasapi.Capture.fromMicrophone(o.microphone, SAMPLE_RATE, 1))
			except OSError as e:
				raise MicrophoneError from e

	def _record(self):
		captures: list[wasapi.Capture] = []
		try:
			# The sources are opened before the countdown,
			# since a Bluetooth headset may take a while to turn its microphone on.
			self._openCaptures(captures)
			self._captures = captures
			tracks = [Track(SAMPLE_RATE, self._options.channels, COMPUTER_MAX_JUMP)]
			if len(captures) == 2:
				# Always mono, so that the voice is in the center.
				tracks.append(Track(SAMPLE_RATE, 1, MICROPHONE_MAX_JUMP))
				if self._options.reduceNoise:
					self._noiseReducer = NoiseReducer()
			self._tracks = TrackGroup(tracks)
			wasapi.raiseThreadPriority()
			for capture in captures:
				capture.discard()
			self._clockStart = wasapi.clock()
			if not self._countDown():
				return
			output = _WavWriter(self._options.path, self._options.channels, self._noiseReducer)
			try:
				with output:
					self._writeTo(output)
			finally:
				if not output.opened:
					self._duration = 0.0
			self.lostBlocks = sum(c.lostBlocks for c in captures)
		finally:
			for capture in captures:
				with contextlib.suppress(OSError):
					capture.close()

	def _toFrames(self, moment: float) -> int:
		"""Converts a time of the computer clock to a position in the tracks."""
		return round((moment - self._clockStart) * SAMPLE_RATE)

	def _readCaptures(self):
		time.sleep(READ_INTERVAL)
		for capture, track in zip(self._captures, self._tracks.tracks, strict=True):
			for block in capture.read():
				track.write(block.data, self._toFrames(block.time), block.lost)

	def _countDown(self) -> bool:
		"""Beeps, analyses the microphone and prepares the tracks. Returns False if it was cancelled."""
		begin = wasapi.clock()
		beeps = [begin + i for i in range(self._options.countdown)] or [begin]
		end = beeps[-1] + (1 if self._options.countdown else BEEP_MARGIN)
		# Each beep is analysed as soon as it was heard, so that a slow computer has time for all of them.
		toAnalyse = list(beeps) if len(self._captures) == 2 else []
		analysis = None
		noticeGiven = False
		while (now := wasapi.clock()) < end or (
			analysis and analysis.is_alive() and now < end + ANALYSIS_TIMEOUT
		):
			if self._stopRequested.is_set():
				return False
			if beeps and now >= beeps[0]:
				beeps.pop(0)
				self._onBeep()
			elif toAnalyse and now >= toAnalyse[0] + ANALYSIS_DELAY:
				start = self._toFrames(toAnalyse.pop(0))
				# In another thread because the captures have to be read in the meantime.
				analysis = threading.Thread(
					target=self._analyse,
					args=(start, *(t.peek() for t in self._tracks.tracks), analysis),
					name="easyRec.analysis",
					daemon=True,
				)
				analysis.start()
			if not noticeGiven and now >= end - NOTICE_MARGIN:
				noticeGiven = True
				self._onRecording()
			self._readCaptures()
		if len(self._captures) == 2:
			# The times of some microphones take a while to become stable. When they change,
			# the microphone is moved in relation to the computer, and so is the leak heard in it.
			microphone = self._tracks.tracks[1]
			self.delayMeasures = [
				(delay + microphone.adjustmentSince(position + delay), confidence)
				for position, delay, confidence in self._measures
			]
			self.microphoneDelay = alignment.chooseDelay(self.delayMeasures)
		delays = [0] * len(self._captures)
		if self.microphoneDelay:
			# The sound of the computer waits for the microphone, or the other way round.
			delays = [max(self.microphoneDelay, 0), max(-self.microphoneDelay, 0)]
		self._tracks.start(self._toFrames(wasapi.clock()), delays)
		return True

	def _analyse(self, start: int, computer: bytes, microphone: bytes, previous: threading.Thread | None):
		"""Analyses what was captured since a beep, which is at the given position."""
		if self._noiseReducer:
			# The last second is enough.
			self._noiseReducer.learn(microphone[-2 * SAMPLE_RATE :])
		measures = alignment.measureDelays(
			computer[start * 2 * self._options.channels :],
			self._options.channels,
			microphone[start * 2 :],
			SAMPLE_RATE,
		)
		if previous:
			previous.join()
		position = start + round(BEEP_LATENCY * SAMPLE_RATE)
		self._measures += [(position, *measure) for measure in measures]

	def _writeTo(self, output: "_WavWriter"):
		tracks = self._tracks
		first = tracks.position
		last = first + MAX_DATA_SIZE // (self._options.channels * 2)
		lastMix = 0.0

		def readTo(moment: float):
			output.write(tracks.readTo(min(self._toFrames(moment), last)))
			self._duration = (tracks.position - first) / SAMPLE_RATE

		try:
			while tracks.position < last and not output.error:
				self._readCaptures()
				now = wasapi.clock()
				if self._stopRequested.is_set():
					# What was playing when the key was pressed still has to arrive.
					if now >= self._stopTime + MIX_DELAY:
						readTo(self._stopTime)
						return
				elif now >= lastMix + MIX_INTERVAL:
					lastMix = now
					readTo(now - MIX_DELAY)
		except OSError:
			# A device was probably disconnected. What had already arrived is kept.
			readTo(wasapi.clock())
			raise


class _WavWriter:
	"""Mixes the tracks and writes a WAV file, in another thread, so as not to delay the capture."""

	def __init__(self, path: str, channels: int, noiseReducer: NoiseReducer | None):
		#: The error that ended the writing, if any. It is raised at the end of the block.
		self.error: Exception | None = None
		#: Whether the file could be created.
		self.opened = False
		self._path = path
		self._channels = channels
		self._noiseReducer = noiseReducer
		#: Sound of the computer whose microphone is still in the noise reducer.
		self._computer = bytearray()
		self._queue: queue.SimpleQueue[list[bytes] | None] = queue.SimpleQueue()
		self._thread = threading.Thread(target=self._run, name="easyRec.writer", daemon=True)

	def __enter__(self) -> "_WavWriter":
		self._thread.start()
		return self

	def write(self, blocks: list[bytes]):
		"""@param blocks: the sound of the computer and, optionally, of the microphone, which is mono."""
		if blocks:
			self._queue.put(blocks)

	def _mix(self, computer: bytes, microphone: bytes | None = None) -> bytes:
		if microphone is None:
			return computer
		if self._noiseReducer:
			microphone = self._noiseReducer.process(microphone)
		return self._mixProcessed(computer, microphone)

	def _mixProcessed(self, computer: bytes, microphone: bytes) -> bytes:
		"""Mixes the microphone with the sound of the computer of the same moment, which waits for it."""
		self._computer += computer
		if self._channels == 2:
			microphone = monoToStereo(microphone)
		size = len(microphone)
		computer = bytes(self._computer[:size])
		del self._computer[:size]
		return addClipped(computer, microphone)

	def _run(self):
		try:
			os.makedirs(os.path.dirname(self._path), exist_ok=True)
			with wave.open(self._path, "wb") as file:
				self.opened = True
				file.setnchannels(self._channels)
				file.setsampwidth(2)
				file.setframerate(SAMPLE_RATE)
				while (blocks := self._queue.get()) is not None:
					# writeframes also updates the header,
					# so the file remains valid even if the computer is turned off during the recording.
					file.writeframes(self._mix(*blocks))
				if self._noiseReducer:
					file.writeframes(self._mixProcessed(b"", self._noiseReducer.flush()))
		except Exception as e:
			self.error = e

	def __exit__(self, excType, exc, traceback):
		self._queue.put(None)
		self._thread.join()
		if self.error and not exc:
			raise self.error
