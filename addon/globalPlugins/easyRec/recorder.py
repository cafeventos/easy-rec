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

from . import wasapi
from .mixer import Mixer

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
#: How long to wait for late sound before mixing it, in seconds.
MIX_DELAY = 0.1
#: Pause between the single beep and the recording when there is no countdown, so that the beep is not recorded.
BEEP_MARGIN = 0.4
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
		@param onBeep: called for each second of the countdown.
		@param onRecording: called immediately before the recording starts.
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

	def stop(self):
		"""Ends the recording, or cancels it if it is still in the countdown."""
		if not self._stopRequested.is_set():
			self._stopTime = time.perf_counter()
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

	def _waitForStart(self, captures: list[wasapi.Capture]) -> bool:
		"""Runs the countdown. Returns False if it was cancelled."""
		waits = [1.0] * self._options.countdown or [BEEP_MARGIN]
		for wait in waits:
			self._onBeep()
			end = time.perf_counter() + wait
			while (remaining := end - time.perf_counter()) > 0:
				if self._stopRequested.wait(min(remaining, 0.1)):
					return False
				for capture in captures:
					# Keeps the buffers of Windows from filling up.
					capture.discard()
		return True

	def _record(self):
		captures: list[wasapi.Capture] = []
		try:
			# The sources are opened before the countdown,
			# since a Bluetooth headset may take a while to turn its microphone on.
			self._openCaptures(captures)
			if not self._waitForStart(captures):
				return
			self._onRecording()
			os.makedirs(os.path.dirname(self._options.path), exist_ok=True)
			with _WavWriter(self._options.path, self._options.channels) as output:
				self._captureTo(captures, output)
			self.lostBlocks = sum(c.lostBlocks for c in captures)
		finally:
			for capture in captures:
				with contextlib.suppress(OSError):
					capture.close()

	def _captureTo(self, captures: list[wasapi.Capture], output: "_WavWriter"):
		mixer = Mixer(SAMPLE_RATE, self._options.channels, len(captures))
		maxFrames = MAX_DATA_SIZE // (self._options.channels * 2)
		wasapi.raiseThreadPriority()
		for capture in captures:
			# Discards what was captured during the countdown.
			capture.discard()
		start = time.perf_counter()
		lastMix = start

		def mixTo(end: float):
			output.write(mixer.mixTo(min(int((end - start) * SAMPLE_RATE), maxFrames)))
			self._duration = mixer.position / SAMPLE_RATE

		try:
			while mixer.position < maxFrames and not output.error:
				time.sleep(READ_INTERVAL)
				for capture, track in zip(captures, mixer.tracks, strict=True):
					data = capture.read()
					track.write(data, int((time.perf_counter() - start) * SAMPLE_RATE))
				now = time.perf_counter()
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
			mixTo(time.perf_counter())
			raise


class _WavWriter:
	"""Writes a WAV file in another thread, so that a slow disk doesn't delay the capture."""

	def __init__(self, path: str, channels: int):
		#: The error that ended the writing, if any. It is raised at the end of the block.
		self.error: Exception | None = None
		self._file = wave.open(path, "wb")
		self._file.setnchannels(channels)
		self._file.setsampwidth(2)
		self._file.setframerate(SAMPLE_RATE)
		self._queue: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()
		self._thread = threading.Thread(target=self._run, name="easyRec.writer", daemon=True)

	def __enter__(self) -> "_WavWriter":
		self._thread.start()
		return self

	def write(self, data: bytes):
		self._queue.put(data)

	def _run(self):
		try:
			with self._file:
				while (data := self._queue.get()) is not None:
					# writeframes also updates the header,
					# so the file remains valid even if the computer is turned off during the recording.
					self._file.writeframes(data)
		except Exception as e:
			self.error = e

	def __exit__(self, excType, exc, traceback):
		self._queue.put(None)
		self._thread.join()
		if self.error and not exc:
			raise self.error
