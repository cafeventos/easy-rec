"""Tests of the timeline, the alignment and the noise reduction. Run with: python -m unittest discover tests"""

import functools
import importlib.util
import math
import pathlib
import random
import unittest
import wave
from array import array

FOLDER = pathlib.Path(__file__).parent.parent / "addon/globalPlugins/easyRec"


def load(name):
	spec = importlib.util.spec_from_file_location(name, FOLDER / f"{name}.py")
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)
	return module


mixer = load("mixer")
alignment = load("alignment")
noise = load("noise")


def pcm(*samples):
	return array("h", samples).tobytes()


def samples(data):
	return array("h", data).tolist()


def mixed(blocks):
	return samples(functools.reduce(mixer.addClipped, blocks))


class MixerTest(unittest.TestCase):
	def test_addClipped(self):
		self.assertEqual(
			samples(mixer.addClipped(pcm(1, 30000, -30000, 5), pcm(2, 30000, -30000, -5))),
			[3, 32767, -32768, 0],
		)

	def test_monoToStereo(self):
		self.assertEqual(samples(mixer.monoToStereo(pcm(1, -2))), [1, 1, -2, -2])

	def mixer(self, count, maxJump=0.02):
		return mixer.TrackGroup([mixer.Track(1000, 1, maxJump) for _i in range(count)])

	def test_silentSourceIsFilled(self):
		m = self.mixer(2)
		m.tracks[0].write(pcm(*[7] * 100), 0)
		self.assertEqual(mixed(m.readTo(100)), [7] * 100)
		self.assertEqual(m.readTo(100), [])

	def test_soundAfterGapKeepsItsTime(self):
		m = self.mixer(1)
		m.tracks[0].write(pcm(*[8] * 10), 0)
		result = mixed(m.readTo(400))
		m.tracks[0].write(pcm(*[9] * 20), 500)
		result += mixed(m.readTo(520))
		self.assertEqual(result, [8] * 10 + [0] * 490 + [9] * 20)

	def test_reportedLoss(self):
		for lost, expected in ((False, [1] * 10 + [2] * 10), (True, [1] * 10 + [0] * 10 + [2] * 10)):
			m = self.mixer(1)
			m.tracks[0].write(pcm(*[1] * 10), 0)
			m.tracks[0].write(pcm(*[2] * 10), 20, lost)
			self.assertEqual(mixed(m.readTo(m.tracks[0].position)), expected)

	def test_blockFromBeforeTheStart(self):
		m = self.mixer(1)
		m.tracks[0].write(pcm(*range(10)), -30)
		m.tracks[0].write(pcm(*range(10)), -4)
		self.assertEqual(mixed(m.readTo(6)), [4, 5, 6, 7, 8, 9])

	def test_jitterDoesNotCut(self):
		m = self.mixer(1)
		expected = list(range(1, 401))
		for i, late in enumerate((0, 15, -5, 10)):
			m.tracks[0].write(pcm(*expected[i * 100 : i * 100 + 100]), i * 100 + late)
		self.assertEqual(mixed(m.readTo(400)), expected)

	def test_driftIsCompensated(self):
		for drift in (-0.0001, 0.0001):
			track = mixer.Track(44100, 2, 0.06)
			for i in range(6000):
				start = round(i * 441 * (1 + drift))
				track.write(bytes(4 * 441), start)
			self.assertLess(abs(track.position - start - 441), 60)

	def test_unreportedLoss(self):
		track = mixer.Track(44100, 1, 0.06)
		for i in range(200):
			track.write(bytes(2 * 441), i * 441 + (500 if i >= 100 else 0))
		self.assertEqual(track.position, 200 * 441 + 500)

	def test_impreciseTimesDoNotDistort(self):
		track = mixer.Track(44100, 1, 0.06)
		rng = random.Random(1)
		positions = []
		for i in range(3000):
			# Up to 1.5 ms, in waves, as in a virtual machine.
			track.write(bytes(2 * 441), i * 441 + round(50 * math.sin(i / 8) + rng.gauss(0, 15)))
			positions.append(track.position - (i + 1) * 441)
		self.assertLessEqual(len(set(positions[60:])), 2)

	def test_firstBlockOutOfPlace(self):
		track = mixer.Track(44100, 1, 0.06)
		for i in range(100):
			track.write(bytes(2 * 441), i * 441 + (400 if i == 0 else 0))
		self.assertLess(abs(track.position - 44100), 10)

	def test_adjustmentSince(self):
		"""The times change by 300 frames, although nothing was lost."""
		track = mixer.Track(44100, 1, 0.06)
		for i in range(200):
			track.write(bytes(2 * 441), i * 441 + (300 if i >= 100 else 0))
		self.assertEqual(track.adjustmentSince(60 * 441), 300)
		self.assertEqual(track.adjustmentSince(150 * 441), 0)
		self.assertEqual(track.position, 200 * 441 + 300)

	def test_delayedTrack(self):
		m = self.mixer(2)
		m.tracks[0].write(pcm(*range(100)), 0)
		m.tracks[1].write(pcm(*[0] * 7, *range(93)), 0)
		m.start(50, [7, 0])
		self.assertEqual(mixed(m.readTo(90)), [2 * i for i in range(43, 83)])

	def test_delayLongerThanTheTrack(self):
		m = self.mixer(1)
		m.tracks[0].write(pcm(*[5] * 10), 0)
		m.start(5, [8])
		self.assertEqual(mixed(m.readTo(18)), [0] * 3 + [5] * 10)


class AlignmentTest(unittest.TestCase):
	def beeps(self, delay, volume):
		"""What the computer plays and what the microphone hears, with a noise of its own."""
		with wave.open(str(FOLDER / "beep.wav")) as f:
			beep = array("h", f.readframes(f.getnframes()))
		reference = array("h", bytes(2 * 44100 * 27 // 10))
		for start in (4000, 48100, 92200):
			reference[start : start + len(beep)] = beep
		rng = random.Random(1)
		microphone = [
			int((reference[i - delay] if 0 <= i - delay < len(reference) else 0) * volume + rng.gauss(0, 20))
			for i in range(len(reference))
		]
		return reference.tobytes(), pcm(*microphone)

	def findDelay(self, reference, microphone):
		return alignment.chooseDelay(alignment.measureDelays(reference, 1, microphone, 44100))

	def test_leak(self):
		self.assertEqual(self.findDelay(*self.beeps(1036, 0.05)), 1036)

	def test_leakBeforeTheComputer(self):
		"""As measured with a headset on Windows 10. Each beep is analysed separately."""
		reference, microphone = self.beeps(-1676, 0.03)
		for start in (2 * 2000, 2 * 46100, 2 * 90200):
			end = start + 2 * 19845
			self.assertEqual(self.findDelay(reference[start:end], microphone[start:end]), -1676)

	def test_silentComputerAfterTheLastBeep(self):
		reference, microphone = self.beeps(1561, 0.05)
		self.assertEqual(self.findDelay(reference[: 2 * 97000], microphone), 1561)
		# When there is no countdown, there is a single beep.
		start = 2 * 88200
		self.assertEqual(self.findDelay(reference[start : 2 * 97000], microphone[start:]), 1561)

	def test_firstDelaysDiffer(self):
		self.assertEqual(alignment.chooseDelay([(1500, 400), (1561, 380)]), 1561)
		self.assertIsNone(alignment.chooseDelay([(1500, 50), (400, 40)]))

	def test_noLeak(self):
		self.assertIsNone(self.findDelay(*self.beeps(1036, 0)))

	def test_silence(self):
		self.assertIsNone(self.findDelay(bytes(100000), bytes(100000)))
		self.assertIsNone(self.findDelay(b"", b""))


class NoiseTest(unittest.TestCase):
	RATE = 44100

	def wave(self, seconds, *parts, noise=0):
		"""Sum of sines, each with a frequency and an amplitude, and of a hiss."""
		rng = random.Random(1)
		return [
			sum(a * math.sin(math.tau * f * i / self.RATE + 1) for f, a in parts) + rng.gauss(0, noise)
			for i in range(int(seconds * self.RATE))
		]

	def reduce(self, values, reducer=None):
		"""Processes in blocks of 50 ms, as in the recording."""
		reducer = reducer or noise.NoiseReducer()
		data = pcm(*map(int, values))
		size = 2 * self.RATE // 20
		return samples(b"".join(reducer.process(data[i : i + size]) for i in range(0, len(data), size)) + reducer.flush())

	def level(self, values):
		return (sum(v * v for v in values) / len(values)) ** 0.5

	def test_hum(self):
		result = self.reduce(self.wave(1, (60, 450)))
		self.assertEqual(len(result), self.RATE)
		self.assertLess(self.level(result), 450 / 2**0.5 / 40)
		self.assertLess(max(map(abs, result)), 60)

	def test_speechIsKept(self):
		hum = self.wave(1, (60, 450), noise=20)
		speech = self.wave(1, (150, 3000), (1000, 2000), (5000, 500))
		reducer = noise.NoiseReducer()
		reducer.learn(pcm(*map(int, hum)))
		result = self.reduce([h + s for h, s in zip(hum, speech)] + hum, reducer)
		self.assertAlmostEqual(self.level(result[2000 : self.RATE]) / self.level(speech), 1, delta=0.03)
		# The hiss continues at a lower volume after the speech.
		self.assertAlmostEqual(self.level(result[-self.RATE // 4 :]), 20 * noise.CLOSED_VOLUME, delta=0.5)

	def test_weakBeginningOfTheWords(self):
		"""The word starts almost as weak as the noise, 0.1 s before the rest."""
		hiss = self.wave(1, noise=20)
		weak = self.wave(0.1, (1000, 30))
		reducer = noise.NoiseReducer()
		reducer.learn(pcm(*map(int, hiss)))
		result = self.reduce(hiss + weak + self.wave(0.5, (1000, 2000)), reducer)
		self.assertGreater(self.level(result[self.RATE : self.RATE + 4410]) / self.level(weak), 0.9)

	def test_speechWhileLearning(self):
		reducer = noise.NoiseReducer()
		reducer.learn(pcm(*map(int, self.wave(1, (300, 3000)))))
		speech = self.wave(1, (300, 3000))
		result = self.reduce(self.wave(0.5, noise=20) + speech, reducer)
		self.assertAlmostEqual(self.level(result[-self.RATE // 2 :]) / self.level(speech), 1, delta=0.03)

	def test_endsRightAfterSpeechStarts(self):
		for size in (441 * 20, 441 * 20 + 5):
			self.assertEqual(len(self.reduce(self.wave(0.3, noise=20)[:size - 441] + [3000, -3000] * 221)), size - 441 + 442)

	def test_extremes(self):
		self.assertEqual(self.reduce([]), [])
		self.assertEqual(noise.NoiseReducer().process(b""), b"")
		self.assertEqual(noise.NoiseReducer().flush(), b"")
		noise.NoiseReducer().learn(b"")
		self.assertEqual(set(self.reduce([0] * 3000)), {0})
		loud = self.reduce([32767 if i // 50 % 2 else -32768 for i in range(5000)])
		self.assertEqual(len(loud), 5000)


if __name__ == "__main__":
	unittest.main()
