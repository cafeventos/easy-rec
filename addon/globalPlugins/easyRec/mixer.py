# Easy Rec: records NVDA and the microphone to WAV files.
# This file is covered by the GNU General Public License, version 2 or later.

"""Timeline and mixing of the captured sound. Has no Windows or NVDA dependency, so it can be tested anywhere.

All sound is 16 bit PCM. "Frames" are samples per channel.
"""

from array import array
from collections import deque

#: Weight of each new block in the average of the deviation from the clock. Corresponds to some 10 seconds,
#: so that the imprecision of the times isn't taken for a drift, which would distort the voice.
SMOOTHING = 0.001
#: Blocks whose average deviation corrects the place of the first one, which may be imprecise.
#: They arrive in half a second, during the countdown.
SETTLING_BLOCKS = 50
#: Average deviation from which the drift of a device is compensated, in seconds.
MAX_DRIFT = 0.0002
#: A deviation larger than this, in seconds, in this number of consecutive blocks, is a loss that Windows did not report.
MIN_PERSISTENT_JUMP = 0.002
PERSISTENT_BLOCKS = 10
#: Deviation considered a real gap when Windows says that sound was lost, in seconds.
MAX_REPORTED_JUMP = 0.003


def addClipped(a: bytes, b: bytes) -> bytes:
	"""Adds two blocks of the same length, limiting the result to the 16 bit range."""
	if not any(a):
		return b
	if not any(b):
		return a
	x = array("h")
	x.frombytes(a)
	y = array("h")
	y.frombytes(b)
	return array(
		"h",
		[
			s if -32768 <= s <= 32767 else (32767 if s > 0 else -32768)
			for s in map(int.__add__, x, y)
		],
	).tobytes()


def monoToStereo(data: bytes) -> bytes:
	mono = array("h", data)
	stereo = array("h", bytes(2 * len(data)))
	stereo[::2] = mono
	stereo[1::2] = mono
	return stereo.tobytes()


class Track:
	"""The sound of one source, aligned to the clock of the recording.

	Windows may deliver nothing while a source is silent, may lose some sound when it starts,
	and each device has its own clock, so the position of each block is checked against its time.
	"""

	def __init__(self, rate: int, channels: int, maxJump: float):
		"""
		@param maxJump: how far a block may be from its place, in seconds, before it is moved there at once.
			It has to be larger than the usual imprecision of the times of the source.
		"""
		self._frameSize = channels * 2
		self._maxJump = rate * maxJump
		self._maxReportedJump = min(rate * MAX_REPORTED_JUMP, self._maxJump)
		self._minPersistentJump = rate * MIN_PERSISTENT_JUMP
		self._recent: deque[int] = deque(maxlen=PERSISTENT_BLOCKS)
		self._maxDrift = rate * MAX_DRIFT
		self._averageDeviation = 0.0
		self._started = False
		#: Deviations of the first blocks, or None after they were used.
		self._settling: list[int] | None = []
		self._buffer = bytearray()
		#: Total frames received or filled in since the start.
		self.position = 0
		#: The corrections made because the times of the blocks changed, although nothing was lost:
		#: the position of each one, and by how many frames what comes after it was moved in total, up to it.
		self._adjustments: list[tuple[int, int]] = []

	def adjustmentSince(self, position: int) -> int:
		"""Returns by how many frames the current sound was moved compared to that of the given position."""
		total = self._adjustments[-1][1] if self._adjustments else 0
		return total - next((t for p, t in reversed(self._adjustments) if p <= position), 0)

	def _adjust(self, data: bytes, frames: int) -> bytes:
		if frames:
			total = self._adjustments[-1][1] if self._adjustments else 0
			self._adjustments.append((self.position, total + frames))
		return self._move(data, frames)

	def write(self, data: bytes, start: int, lost: bool = False):
		"""Adds a block.

		@param start: the frame of the recording in which the block was captured. May be negative.
		@param lost: whether Windows reported that there was a loss before this block.
		"""
		deviation = start - self.position
		if not self._started or abs(deviation) > (self._maxReportedJump if lost else self._maxJump):
			data = self._move(data, deviation)
			self._started = bool(data)
			self._settling = []
		elif self._settling is not None:
			self._settling.append(deviation)
			if len(self._settling) == SETTLING_BLOCKS:
				data = self._adjust(data, round(sum(self._settling) / SETTLING_BLOCKS))
				self._settling = None
				self._averageDeviation = 0.0
		elif self._isPersistent(deviation):
			data = self._adjust(data, round(sum(self._recent) / PERSISTENT_BLOCKS))
			self._recent.clear()
			self._averageDeviation = 0.0
		else:
			# The clocks of the devices drift apart slowly. One frame at a time, the compensation is not heard.
			self._averageDeviation += (deviation - self._averageDeviation) * SMOOTHING
			if self._averageDeviation > self._maxDrift:
				# Repeats a frame, which is less noticeable than silence.
				data = data[: self._frameSize] + data
				self._adjustments.append((self.position, self.adjustmentSince(-1) + 1))
				self._averageDeviation -= 1
			elif self._averageDeviation < -self._maxDrift:
				data = self._adjust(data, -1)
				self._averageDeviation += 1
		self._buffer += data
		self.position += len(data) // self._frameSize

	def _isPersistent(self, deviation: int) -> bool:
		self._recent.append(deviation)
		return len(self._recent) == PERSISTENT_BLOCKS and (
			min(self._recent) > self._minPersistentJump or max(self._recent) < -self._minPersistentJump
		)

	def _move(self, data: bytes, frames: int) -> bytes:
		"""Makes a block start later, by adding silence before it, or earlier, by returning only its end."""
		if frames > 0:
			self.padTo(self.position + frames)
			return data
		return data[-frames * self._frameSize :]

	def padTo(self, position: int):
		"""Fills with silence up to the given position."""
		missing = position - self.position
		if missing > 0:
			self._buffer += bytes(missing * self._frameSize)
			self.position = position

	def peek(self) -> bytes:
		"""Returns everything that was not read yet, without removing it."""
		return bytes(self._buffer)

	def seek(self, position: int):
		"""Discards what is before the given position, from which the next reading starts.

		If it was already discarded, it is replaced by silence.
		"""
		skip = position - (self.position - len(self._buffer) // self._frameSize)
		if skip >= 0:
			self.padTo(position)
			del self._buffer[: skip * self._frameSize]
		else:
			self._buffer[:0] = bytes(-skip * self._frameSize)

	def read(self, frames: int) -> bytes:
		size = frames * self._frameSize
		data = bytes(self._buffer[:size])
		del self._buffer[:size]
		return data


class TrackGroup:
	"""Keeps the tracks together.

	Nothing can be read until L{start} is called, but the tracks can already be written.
	"""

	def __init__(self, tracks: list[Track]):
		self.tracks = tracks
		self._delays = [0] * len(tracks)
		self.position = 0

	def start(self, position: int, delays: list[int]):
		"""Sets where the reading starts.

		@param delays: how many frames to delay each track, 0 or more.
		"""
		self.position = position
		self._delays = delays
		for track, delay in zip(self.tracks, delays, strict=True):
			track.seek(position - delay)

	def readTo(self, position: int) -> list[bytes]:
		"""Returns the sound of each track from the end of the last call up to the given position.

		All blocks have the same number of frames. Returns an empty list if there is nothing new.
		"""
		frames = position - self.position
		if frames <= 0:
			return []
		blocks = []
		for track, delay in zip(self.tracks, self._delays, strict=True):
			track.padTo(position - delay)
			blocks.append(track.read(frames))
		self.position = position
		return blocks
