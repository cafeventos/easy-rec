"""Tests of the timeline and the mixing. Run with: python -m unittest discover tests"""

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


def pcm(*samples):
	return array("h", samples).tobytes()


def samples(data):
	return array("h", data).tolist()


class MixerTest(unittest.TestCase):
	def test_addClipped(self):
		self.assertEqual(
			samples(mixer.addClipped(pcm(1, 30000, -30000, 5), pcm(2, 30000, -30000, -5))),
			[3, 32767, -32768, 0],
		)

	def mixer(self, count, maxJump=0.02):
		return mixer.Mixer([mixer.Track(1000, 1, maxJump) for _i in range(count)])

	def test_silentSourceIsFilled(self):
		m = self.mixer(2)
		m.tracks[0].write(pcm(*[7] * 100), 0)
		self.assertEqual(samples(m.mixTo(100)), [7] * 100)
		self.assertEqual(m.mixTo(100), b"")

	def test_soundAfterGapKeepsItsTime(self):
		m = self.mixer(1)
		m.tracks[0].write(pcm(*[8] * 10), 0)
		result = samples(m.mixTo(400))
		m.tracks[0].write(pcm(*[9] * 20), 500)
		result += samples(m.mixTo(520))
		self.assertEqual(result, [8] * 10 + [0] * 490 + [9] * 20)

	def test_reportedLoss(self):
		for lost, expected in ((False, [1] * 10 + [2] * 10), (True, [1] * 10 + [0] * 10 + [2] * 10)):
			m = self.mixer(1)
			m.tracks[0].write(pcm(*[1] * 10), 0)
			m.tracks[0].write(pcm(*[2] * 10), 20, lost)
			self.assertEqual(samples(m.mixTo(m.tracks[0].position)), expected)

	def test_blockFromBeforeTheStart(self):
		m = self.mixer(1)
		m.tracks[0].write(pcm(*range(10)), -30)
		m.tracks[0].write(pcm(*range(10)), -4)
		self.assertEqual(samples(m.mixTo(6)), [4, 5, 6, 7, 8, 9])

	def test_jitterDoesNotCut(self):
		m = self.mixer(1)
		expected = list(range(1, 401))
		for i, late in enumerate((0, 15, -5, 10)):
			m.tracks[0].write(pcm(*expected[i * 100 : i * 100 + 100]), i * 100 + late)
		self.assertEqual(samples(m.mixTo(400)), expected)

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
		noise = random.Random(1)
		positions = []
		for i in range(3000):
			# Up to 1.5 ms, in waves, as in a virtual machine.
			track.write(bytes(2 * 441), i * 441 + round(50 * math.sin(i / 8) + noise.gauss(0, 15)))
			positions.append(track.position - (i + 1) * 441)
		self.assertLessEqual(len(set(positions[60:])), 2)

	def test_firstBlockOutOfPlace(self):
		track = mixer.Track(44100, 1, 0.06)
		for i in range(100):
			track.write(bytes(2 * 441), i * 441 + (400 if i == 0 else 0))
		self.assertLess(abs(track.position - 44100), 10)

	def test_delayedTrack(self):
		m = self.mixer(2)
		m.tracks[0].write(pcm(*range(100)), 0)
		m.tracks[1].write(pcm(*[0] * 7, *range(93)), 0)
		m.start(50, [7, 0])
		self.assertEqual(samples(m.mixTo(90)), [2 * i for i in range(43, 83)])

	def test_delayLongerThanTheTrack(self):
		m = self.mixer(1)
		m.tracks[0].write(pcm(*[5] * 10), 0)
		m.start(5, [8])
		self.assertEqual(samples(m.mixTo(18)), [0] * 3 + [5] * 10)


class AlignmentTest(unittest.TestCase):
	def beeps(self, delay, volume):
		"""What the computer plays and what the microphone hears, with a noise of its own."""
		with wave.open(str(FOLDER / "beep.wav")) as f:
			beep = array("h", f.readframes(f.getnframes()))
		reference = array("h", bytes(2 * 44100 * 27 // 10))
		for start in (4000, 48100, 92200):
			reference[start : start + len(beep)] = beep
		noise = random.Random(1)
		microphone = [
			int((reference[i - delay] if i >= delay else 0) * volume + noise.gauss(0, 20))
			for i in range(len(reference))
		]
		return reference.tobytes(), pcm(*microphone)

	def findDelay(self, *args):
		return alignment.chooseDelay(alignment.measureDelays(*args))

	def test_leak(self):
		self.assertEqual(self.findDelay(*self.beeps(1036, 0.05), 1, 44100), 1036)

	def test_silentComputerAfterTheLastBeep(self):
		reference, microphone = self.beeps(1561, 0.05)
		self.assertEqual(self.findDelay(reference[: 2 * 97000], microphone, 1, 44100), 1561)
		# When there is no countdown, there is a single beep.
		start = 2 * 88200
		self.assertEqual(self.findDelay(reference[start : 2 * 97000], microphone[start:], 1, 44100), 1561)

	def test_firstDelaysDiffer(self):
		self.assertEqual(alignment.chooseDelay([(1500, 400), (1561, 380)]), 1561)
		self.assertIsNone(alignment.chooseDelay([(1500, 50), (400, 40)]))

	def test_noLeak(self):
		self.assertIsNone(self.findDelay(*self.beeps(1036, 0), 1, 44100))

	def test_silence(self):
		self.assertIsNone(self.findDelay(bytes(100000), bytes(100000), 1, 44100))
		self.assertIsNone(self.findDelay(b"", b"", 2, 44100))


if __name__ == "__main__":
	unittest.main()
