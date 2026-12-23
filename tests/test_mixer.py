"""Tests of the timeline and the mixing. Run with: python -m unittest discover tests"""

import importlib.util
import pathlib
import unittest
from array import array

PATH = pathlib.Path(__file__).parent.parent / "addon/globalPlugins/easyRec/mixer.py"
spec = importlib.util.spec_from_file_location("mixer", PATH)
mixer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mixer)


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


if __name__ == "__main__":
	unittest.main()
