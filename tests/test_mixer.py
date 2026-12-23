"""Tests of the timeline and the mixing. Run with: python -m unittest discover tests"""

import importlib.util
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

	def test_silentSourceIsFilled(self):
		m = mixer.Mixer(1000, 1, 2)
		m.tracks[0].write(pcm(*[7] * 100), 100)
		self.assertEqual(samples(m.mixTo(100)), [7] * 100)
		self.assertEqual(m.mixTo(100), b"")

	def test_soundAfterGapKeepsItsTime(self):
		m = mixer.Mixer(1000, 1, 1)
		# Nothing for 500 frames, then 20 frames that end at 520.
		result = samples(m.mixTo(400))
		m.tracks[0].write(pcm(*[9] * 20), 520)
		result += samples(m.mixTo(520))
		self.assertEqual(result, [0] * 500 + [9] * 20)

	def test_jitterDoesNotCut(self):
		m = mixer.Mixer(1000, 1, 1)
		expected = list(range(1, 401))
		for i, late in enumerate((0, 30, 5, 50)):
			m.tracks[0].write(pcm(*expected[i * 100 : i * 100 + 100]), (i + 1) * 100 + late)
		self.assertEqual(samples(m.mixTo(400)), expected)

	def test_fastClockIsCorrected(self):
		m = mixer.Mixer(1000, 2, 1)
		now = 0
		for _i in range(200):
			now += 100
			m.tracks[0].write(bytes(4 * 110), now)
			m.mixTo(now)
			self.assertLessEqual(m.tracks[0].position - now, 60)

	def test_exactLength(self):
		m = mixer.Mixer(44100, 2, 2)
		total = sum(len(m.mixTo(p)) for p in (100, 100, 5000, 44100))
		self.assertEqual(total, 44100 * 4)

	def test_delayedTrack(self):
		m = mixer.Mixer(1000, 1, 2)
		m.tracks[0].write(pcm(*range(100)), 100)
		m.tracks[1].write(pcm(*[0] * 7, *range(93)), 100)
		m.start(50, [7, 0])
		self.assertEqual(samples(m.mixTo(90)), [2 * i for i in range(43, 83)])

	def test_delayLongerThanTheTrack(self):
		m = mixer.Mixer(1000, 1, 1)
		m.tracks[0].write(pcm(*[5] * 10), 10)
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

	def test_leak(self):
		self.assertEqual(alignment.findDelay(*self.beeps(1036, 0.05), 1, 44100), 1036)

	def test_noLeak(self):
		self.assertIsNone(alignment.findDelay(*self.beeps(1036, 0), 1, 44100))

	def test_silence(self):
		self.assertIsNone(alignment.findDelay(bytes(100000), bytes(100000), 1, 44100))
		self.assertIsNone(alignment.findDelay(b"", b"", 2, 44100))


if __name__ == "__main__":
	unittest.main()
