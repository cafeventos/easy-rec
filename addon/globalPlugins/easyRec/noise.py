# Easy Rec: records NVDA and the microphone to WAV files.
# This file is covered by the GNU General Public License, version 2 or later.

"""Reduces the background noise of the microphone.

Removes the hum of the mains, which often comes from the power supply of a laptop,
and lowers what is left, such as the hiss, while nobody is speaking.
Has no Windows or NVDA dependency. NumPy is not available in NVDA, so the calculations are in plain Python.
"""

from array import array
from collections import deque
from collections.abc import Sequence
from operator import mul

#: The only rate for which the filter was calculated.
RATE = 44100
#: Elliptic high-pass filter of order 4: 0.3 dB of ripple above 95 Hz, 33 dB less at 50 Hz and 57 dB less at 60 Hz.
#: Two sections, each with b0, b1, b2, a1 and a2.
HUM_FILTER = (
	(0.9524567942780023, -1.9048984003899545, 0.9524567942780023, -1.9751060059636505, 0.9754170735332192),
	(1.0, -1.999924710411161, 1.0, -1.9964245514322325, 0.9965887561104332),
)
#: Size of the blocks whose level is measured, in frames. 10 ms.
BLOCK = 441
#: How many times louder than the noise a block has to be to be considered speech.
SPEECH_RATIO = 2
#: Volume of what is not speech. Not zero, since complete silence between the words would sound strange.
CLOSED_VOLUME = 0.3
#: For how long the volume is kept after the speech, in blocks, so as not to cut the end of the words.
HOLD = 40
#: How long before the speech the volume goes up, in blocks. Words often begin with sounds as weak as the noise.
LOOKAHEAD = 15
#: How much the volume can go down in each block after that.
CLOSING_STEP = 0.04
#: How much the estimated noise can go up in each block. In 10 seconds of continuous speech, it goes up 35%.
NOISE_RISE = 1.0003
#: Noise considered at least, so that the quietest microphones are not always open.
MIN_NOISE = 2.0


class NoiseReducer:
	"""Processes the consecutive blocks of a mono microphone.

	What comes out is a little late in relation to what goes in, so L{flush} has to be called at the end.
	"""

	def __init__(self):
		#: Memory of the filter. None before the first block.
		self._state: tuple[float, float, float, float] | None = None
		self._noise: float | None = None
		#: What is not enough for a whole block yet.
		self._rest: list[float] = []
		#: Blocks waiting for what comes after them.
		self._waiting: deque[list[float]] = deque()
		#: For how many blocks the volume still has to be kept, from the oldest one waiting.
		self._hold = 0
		self._volume = CLOSED_VOLUME

	def _removeHum(self, samples: Sequence[float]) -> list[float]:
		if not samples:
			return []
		if self._state is None:
			# Starts with the first block backwards and upside down, which is a smooth continuation into the past.
			# Otherwise the filter would take a while to settle, and the hum would be heard at the beginning.
			self._state = (0.0, 0.0, 0.0, 0.0)
			first = samples[0]
			self._removeHum([2 * first - s for s in reversed(samples[1 : RATE // 10])])
		(b0, b1, b2, a1, a2), (_c0, c1, _c2, d1, d2) = HUM_FILTER
		s1, s2, t1, t2 = self._state
		result = []
		append = result.append
		for x in samples:
			y = b0 * x + s1
			s1 = b1 * x - a1 * y + s2
			s2 = b2 * x - a2 * y
			# In the second section, the first and the third coefficients are 1.
			z = y + t1
			t1 = c1 * y - d1 * z + t2
			t2 = y - d2 * z
			append(z)
		self._state = (s1, s2, t1, t2)
		return result

	@staticmethod
	def _level(samples: list[float]) -> float:
		return (sum(map(mul, samples, samples)) / len(samples)) ** 0.5

	def learn(self, data: bytes):
		"""Measures the noise in a recording made before the first block, which should have some silence."""
		# Another object, since this sound is not followed immediately by the first block.
		samples = NoiseReducer()._removeHum(array("h", data))
		levels = sorted(self._level(samples[i : i + BLOCK]) for i in range(0, len(samples) - BLOCK + 1, BLOCK))
		if levels:
			self._noise = max(levels[len(levels) // 4], MIN_NOISE)

	def process(self, data: bytes) -> bytes:
		self._rest += self._removeHum(array("h", data))
		result = array("h")
		end = len(self._rest) // BLOCK * BLOCK
		for start in range(0, end, BLOCK):
			block = self._rest[start : start + BLOCK]
			self._waiting.append(block)
			if self._isSpeech(block):
				self._hold = len(self._waiting) + HOLD
			if len(self._waiting) > LOOKAHEAD:
				result.extend(self._adjustVolume(self._waiting.popleft()))
		del self._rest[:end]
		return result.tobytes()

	def flush(self) -> bytes:
		"""Returns what is still missing."""
		result = array("h")
		for block in (*self._waiting, self._rest):
			if block:
				result.extend(self._adjustVolume(block))
		self._waiting.clear()
		self._rest = []
		return result.tobytes()

	def _isSpeech(self, block: list[float]) -> bool:
		level = self._level(block)
		if self._noise is None:
			self._noise = max(level, MIN_NOISE)
		speech = level > self._noise * SPEECH_RATIO
		if level < self._noise:
			self._noise = max(self._noise * 0.9 + level * 0.1, MIN_NOISE)
		else:
			self._noise *= NOISE_RISE
		return speech

	def _adjustVolume(self, block: list[float]) -> list[int]:
		before = self._volume
		after = self._volume = 1.0 if self._hold else max(before - CLOSING_STEP, CLOSED_VOLUME)
		self._hold = max(self._hold - 1, 0)
		if before == after:
			block = [s * after for s in block] if after != 1 else block
		else:
			step = (after - before) / len(block)
			block = [s * (before + step * i) for i, s in enumerate(block)]
		return [round(s) if -32768 < s < 32767 else (32767 if s > 0 else -32768) for s in block]
