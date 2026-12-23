# Easy Rec: records NVDA and the microphone to WAV files.
# This file is covered by the GNU General Public License, version 2 or later.

"""The recording itself, which runs in its own thread."""

import contextlib
import os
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

#: Interval between readings, in seconds.
READ_INTERVAL = 0.02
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
	rate: int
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
				captures.append(wasapi.Capture.fromProcess(os.getpid(), o.rate, o.channels))
			except (OSError, AttributeError) as e:
				raise NvdaCaptureError from e
		else:
			captures.append(wasapi.Capture.fromComputer(o.rate, o.channels))
		if o.source in (SOURCE_NVDA_MIC, SOURCE_COMPUTER_MIC):
			try:
				captures.append(wasapi.Capture.fromMicrophone(o.microphone, o.rate, o.channels))
			except OSError as e:
				raise MicrophoneError from e

	def _waitForStart(self) -> bool:
		"""Runs the countdown. Returns False if it was cancelled."""
		waits = [1.0] * self._options.countdown or [BEEP_MARGIN]
		for wait in waits:
			self._onBeep()
			if self._stopRequested.wait(wait):
				return False
		return True

	def _record(self):
		captures: list[wasapi.Capture] = []
		try:
			# The sources are opened before the countdown,
			# since a Bluetooth headset may take a while to turn its microphone on.
			self._openCaptures(captures)
			if not self._waitForStart():
				return
			self._onRecording()
			os.makedirs(os.path.dirname(self._options.path), exist_ok=True)
			with wave.open(self._options.path, "wb") as output:
				output.setnchannels(self._options.channels)
				output.setsampwidth(2)
				output.setframerate(self._options.rate)
				self._captureTo(captures, output)
		finally:
			for capture in captures:
				with contextlib.suppress(OSError):
					capture.close()

	def _captureTo(self, captures: list[wasapi.Capture], output: wave.Wave_write):
		o = self._options
		mixer = Mixer(o.rate, o.channels, len(captures))
		maxFrames = MAX_DATA_SIZE // (o.channels * 2)
		for capture in captures:
			# Discards what was captured during the countdown.
			capture.read()
		start = time.perf_counter()

		def write(end: float):
			# writeframes also updates the header,
			# so the file remains valid even if the computer is turned off during the recording.
			output.writeframes(mixer.mixTo(min(int((end - start) * o.rate), maxFrames)))
			self._duration = mixer.position / o.rate

		try:
			while mixer.position < maxFrames:
				stopping = self._stopRequested.wait(READ_INTERVAL)
				if stopping:
					# What was playing when the key was pressed still has to arrive.
					time.sleep(MIX_DELAY)
				for capture, track in zip(captures, mixer.tracks, strict=True):
					data = capture.read()
					track.write(data, int((time.perf_counter() - start) * o.rate))
				if stopping:
					write(self._stopTime)
					return
				write(time.perf_counter() - MIX_DELAY)
		except OSError:
			# A device was probably disconnected. What was already mixed is kept.
			write(time.perf_counter())
			raise
