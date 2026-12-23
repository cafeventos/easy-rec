# Easy Rec: records NVDA and the microphone to WAV files.
# This file is covered by the GNU General Public License, version 2 or later.

"""Finds out how late the microphone hears what the computer plays.

Many headsets, above all those with a 3.5 mm plug, leak the sound of the headphones into the microphone.
As the microphone and the sound captured directly from Windows don't take the same time to reach the recording,
the leak would be heard as a second voice. Once the delay is known, the two can be put together, and sound like one.

Has no Windows or NVDA dependency. NumPy is not available in NVDA, so the calculations are in plain Python.
"""

import cmath
from array import array

#: Size of each analysed excerpt, in frames. A power of 2, longer than the beep plus the largest delay.
WINDOW = 16384
#: Excerpts to analyse, at most.
MAX_WINDOWS = 3
BLOCK = 1024
#: Frequencies used, in Hz. Leaves out the hum of the mains, and what is barely present in leaks and beeps.
MIN_FREQUENCY = 600
MAX_FREQUENCY = 9000
#: How many blocks before the loudest one an excerpt starts. Has to include the beginning of the sound
#: and the leak, which may come before it.
MARGIN = 8
#: Delays considered, in seconds. A negative one means that the microphone delivers the sound first:
#: on Windows 10, the sound captured from NVDA alone may come almost 40 ms after the leak.
MIN_DELAY = -0.1
MAX_DELAY = 0.2
#: How much the delay found in an excerpt has to stand out from the others to be trusted by itself.
#: Someone talking during the beep rarely goes beyond this. A leak in silence does, even if weak.
MIN_CONFIDENCE = 60
#: Difference tolerated between the delays of different excerpts, in frames.
TOLERANCE = 12


def _fft(x: list[complex]) -> list[complex]:
	n = len(x)
	if n == 1:
		return x
	even = _fft(x[::2])
	odd = [a * b for a, b in zip(_fft(x[1::2]), _twiddles(n))]
	return [a + b for a, b in zip(even, odd)] + [a - b for a, b in zip(even, odd)]


_twiddleCache: dict[int, list[complex]] = {}


def _twiddles(n: int) -> list[complex]:
	if n not in _twiddleCache:
		_twiddleCache[n] = [cmath.exp(-2j * cmath.pi * k / n) for k in range(n // 2)]
	return _twiddleCache[n]


def _findExcerpts(reference: array) -> list[int]:
	"""Returns where the loudest sounds of the reference start."""
	energies = [
		sum((b - a) ** 2 for a, b in zip(reference[i : i + BLOCK : 4], reference[i + 1 : i + BLOCK : 4]))
		for i in range(0, len(reference) - BLOCK, BLOCK)
	]
	loudest = max(energies, default=0)
	starts: list[int] = []
	for energy, index in sorted(((e, i) for i, e in enumerate(energies)), reverse=True):
		if energy <= loudest / 10 or len(starts) == MAX_WINDOWS:
			break
		start = max((index - MARGIN) * BLOCK, 0)
		if start + WINDOW <= len(reference) and all(abs(start - s) >= WINDOW for s in starts):
			starts.append(start)
	return sorted(starts)


def _measure(reference: array, microphone: array, rate: int) -> tuple[int, float]:
	"""Returns the most likely delay in an excerpt, and how much it stands out from the others."""
	# Two real signals in the same transform: one in the real part, the other in the imaginary part.
	both = _fft(list(map(complex, reference, microphone)))
	bins = range(int(MIN_FREQUENCY * WINDOW / rate), int(MAX_FREQUENCY * WINDOW / rate))
	references = []
	microphones = []
	for i in bins:
		a = both[i]
		b = both[WINDOW - i].conjugate()
		references.append((a + b) / 2)
		microphones.append((a - b) / 2j)
	powers = [abs(r) ** 2 for r in references]
	floor = max(powers) / 1000 or 1
	# The response of the path from the computer to the microphone.
	spectrum = [0j] * WINDOW
	for i, r, m, power in zip(bins, references, microphones, powers):
		# It is conjugated so that the forward transform works as the inverse one.
		spectrum[i] = r * m.conjugate() / (power + floor)
	response = [abs(v) for v in _fft(spectrum)]
	# Negative delays are at the end of the response, which is where negative indices point to.
	best = max(range(int(MIN_DELAY * rate), int(MAX_DELAY * rate)), key=lambda d: response[d])
	return best, response[best] / (sorted(response)[WINDOW // 2] or 1)


def measureDelays(reference: bytes, referenceChannels: int, microphone: bytes, rate: int) -> list[tuple[int, float]]:
	"""Measures how many frames later the loudest sounds of the reference appear in the microphone.

	Both are 16 bit PCM that start at the same moment. The microphone is mono.
	Returns the delay found in each excerpt and how much it stands out from the others.
	"""
	ref = array("h", reference)[::referenceChannels]
	mic = array("h", microphone)
	# Windows delivers nothing while the computer is silent, so the reference may end right after the last beep.
	size = max(len(ref), len(mic))
	for signal in (ref, mic):
		signal.extend([0] * (size - len(signal)))
	return [
		_measure(ref[start : start + WINDOW], mic[start : start + WINDOW], rate)
		for start in _findExcerpts(ref)
	]


def chooseDelay(measures: list[tuple[int, float]]) -> int | None:
	"""Returns the delay according to L{measureDelays}, or None if the microphone doesn't hear the reference."""
	# Someone talking during the beeps leads to random delays, which don't repeat.
	# The last ones are the closest to the recording.
	for delay, _confidence in reversed(measures):
		if sum(abs(delay - other) <= TOLERANCE for other, _c in measures) >= 2:
			return delay
	for delay, confidence in reversed(measures):
		if confidence >= MIN_CONFIDENCE:
			return delay
	return None
