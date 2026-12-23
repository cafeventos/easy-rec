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
from .mixer import Mixer, Track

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
#: How long after the last beep its sound is analysed, in seconds. Has to include the whole excerpt that is analysed.
ANALYSIS_DELAY = 0.45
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
		#: What the delay was based on, to investigate problems.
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
				captures.append(wasapi.Capture.fromMicrophone(o.microphone, SAMPLE_RATE, o.channels))
			except OSError as e:
				raise MicrophoneError from e

	def _record(self):
		captures: list[wasapi.Capture] = []
		try:
			# The sources are opened before the countdown,
			# since a Bluetooth headset may take a while to turn its microphone on.
			self._openCaptures(captures)
			self._captures = captures
			self._mixer = Mixer(
				[
					Track(SAMPLE_RATE, self._options.channels, maxJump)
					for _capture, maxJump in zip(captures, (COMPUTER_MAX_JUMP, MICROPHONE_MAX_JUMP))
				],
			)
			wasapi.raiseThreadPriority()
			for capture in captures:
				capture.discard()
			self._clockStart = wasapi.clock()
			if not self._countDown():
				return
			output = _WavWriter(self._options.path, self._options.channels)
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
		for capture, track in zip(self._captures, self._mixer.tracks, strict=True):
			for block in capture.read():
				track.write(block.data, self._toFrames(block.time), block.lost)

	def _countDown(self) -> bool:
		"""Beeps, finds the delay of the microphone and prepares the mixer. Returns False if it was cancelled."""
		begin = wasapi.clock()
		beeps = [begin + i for i in range(self._options.countdown)] or [begin]
		end = beeps[-1] + (1 if self._options.countdown else BEEP_MARGIN)
		analysis = None
		noticeGiven = False
		while (now := wasapi.clock()) < end or (
			analysis and analysis.is_alive() and now < end + ANALYSIS_TIMEOUT
		):
			if self._stopRequested.is_set():
				return False
			if beeps and now >= beeps[0]:
				lastBeep = beeps.pop(0)
				self._onBeep()
			elif not beeps and not analysis and len(self._captures) == 2 and now >= lastBeep + ANALYSIS_DELAY:
				# In another thread because the captures have to be read in the meantime.
				analysis = threading.Thread(
					target=self._findDelay,
					args=[t.peek() for t in self._mixer.tracks],
					name="easyRec.analysis",
					daemon=True,
				)
				analysis.start()
			if not noticeGiven and now >= end - NOTICE_MARGIN:
				noticeGiven = True
				self._onRecording()
			self._readCaptures()
		delays = [0] * len(self._captures)
		if self.microphoneDelay:
			# The sound of the computer waits for the microphone, or the other way round.
			delays = [max(self.microphoneDelay, 0), max(-self.microphoneDelay, 0)]
		self._mixer.start(self._toFrames(wasapi.clock()), delays)
		return True

	def _findDelay(self, computer: bytes, microphone: bytes):
		self.delayMeasures = alignment.measureDelays(
			computer,
			microphone,
			self._options.channels,
			SAMPLE_RATE,
		)
		self.microphoneDelay = alignment.chooseDelay(self.delayMeasures)

	def _writeTo(self, output: "_WavWriter"):
		mixer = self._mixer
		first = mixer.position
		last = first + MAX_DATA_SIZE // (self._options.channels * 2)
		lastMix = 0.0

		def mixTo(moment: float):
			output.write(mixer.mixTo(min(self._toFrames(moment), last)))
			self._duration = (mixer.position - first) / SAMPLE_RATE

		try:
			while mixer.position < last and not output.error:
				self._readCaptures()
				now = wasapi.clock()
				if self._stopRequested.is_set():
					# What was playing when the key was pressed still has to arrive.
					if now >= self._stopTime + MIX_DELAY:
						mixTo(self._stopTime)
						return
				elif now >= lastMix + MIX_INTERVAL:
					lastMix = now
					mixTo(now - MIX_DELAY)
		except OSError:
			# A device was probably disconnected. What had already arrived is kept.
			mixTo(wasapi.clock())
			raise


class _WavWriter:
	"""Writes a WAV file in another thread, so that a slow disk doesn't delay the capture."""

	def __init__(self, path: str, channels: int):
		#: The error that ended the writing, if any. It is raised at the end of the block.
		self.error: Exception | None = None
		#: Whether the file could be created.
		self.opened = False
		self._path = path
		self._channels = channels
		self._queue: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()
		self._thread = threading.Thread(target=self._run, name="easyRec.writer", daemon=True)

	def __enter__(self) -> "_WavWriter":
		self._thread.start()
		return self

	def write(self, data: bytes):
		self._queue.put(data)

	def _run(self):
		try:
			os.makedirs(os.path.dirname(self._path), exist_ok=True)
			with wave.open(self._path, "wb") as file:
				self.opened = True
				file.setnchannels(self._channels)
				file.setsampwidth(2)
				file.setframerate(SAMPLE_RATE)
				while (data := self._queue.get()) is not None:
					# writeframes also updates the header,
					# so the file remains valid even if the computer is turned off during the recording.
					file.writeframes(data)
		except Exception as e:
			self.error = e

	def __exit__(self, excType, exc, traceback):
		self._queue.put(None)
		self._thread.join()
		if self.error and not exc:
			raise self.error
