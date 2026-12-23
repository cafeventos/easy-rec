# Easy Rec: records NVDA and the microphone to WAV files.
# This file is covered by the GNU General Public License, version 2 or later.

"""Timeline and mixing of the captured sound. Has no Windows or NVDA dependency, so it can be tested anywhere.

All sound is 16 bit PCM. "Frames" are samples per channel.
"""

from array import array

#: How far (in seconds) a source may be from the clock before it is corrected.
#: It has to be larger than the usual delivery jitter, and small enough not to be noticed.
MAX_DEVIATION = 0.06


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


class Track:
	"""The sound of one source, aligned to the clock of the recording.

	Windows delivers nothing while a source is silent, and each device has its own clock,
	so the position of each block is checked against the time elapsed since the start.
	"""

	def __init__(self, rate: int, channels: int):
		self._frameSize = channels * 2
		self._maxDeviation = int(rate * MAX_DEVIATION)
		self._buffer = bytearray()
		#: Total frames received or filled in since the start.
		self.position = 0

	def write(self, data: bytes, now: int):
		"""Adds a block that ended at frame C{now} of the recording."""
		frames = len(data) // self._frameSize
		if not frames:
			return
		deviation = now - (self.position + frames)
		if deviation > self._maxDeviation:
			self.padTo(self.position + deviation)
		elif deviation < -self._maxDeviation:
			drop = min(-deviation, frames)
			data = data[drop * self._frameSize :]
			frames -= drop
		self._buffer += data
		self.position += frames

	def padTo(self, position: int):
		"""Fills with silence up to the given position."""
		missing = position - self.position
		if missing > 0:
			self._buffer += bytes(missing * self._frameSize)
			self.position = position

	def read(self, frames: int) -> bytes:
		size = frames * self._frameSize
		data = bytes(self._buffer[:size])
		del self._buffer[:size]
		return data


class Mixer:
	"""Joins the tracks in a single sequence of blocks."""

	def __init__(self, rate: int, channels: int, trackCount: int):
		self.tracks = [Track(rate, channels) for _i in range(trackCount)]
		self.position = 0

	def mixTo(self, position: int) -> bytes:
		"""Returns the mixed sound from the end of the last call up to the given position."""
		frames = position - self.position
		if frames <= 0:
			return b""
		result = b""
		for track in self.tracks:
			track.padTo(position)
			block = track.read(frames)
			result = addClipped(result, block) if result else block
		self.position = position
		return result
