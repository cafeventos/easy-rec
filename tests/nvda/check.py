"""Checks the recordings made by easyRecTest: python check.py folder card"""

import json
import math
import pathlib
import sys
import wave
from array import array

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent.parent / "addon/globalPlugins/easyRec"))
import alignment  # noqa: E402

RATE = 44100


def toneLevel(samples):
	"""Level of the 1 kHz tone (Goertzel), averaged over windows of 0.1 s that have no speech."""
	size = RATE // 10
	levels = []
	for start in range(0, len(samples) - size, size):
		coefficient = 2 * math.cos(math.tau * 1000 / RATE)
		a = b = 0.0
		for s in samples[start : start + size]:
			a, b = s + coefficient * a - b, a
		levels.append(math.sqrt(max(a * a + b * b - coefficient * a * b, 0)) * 2 / size)
	levels.sort()
	return levels[len(levels) // 4]


def repetition(samples):
	"""How strong a second voice is: the peak of the cepstrum between 3 and 200 ms, compared to the typical value."""
	size = alignment.WINDOW
	spread = 16
	total = [0.0] * (size // spread)
	for start in range(RATE // 2, len(samples) - size, size // 2):
		window = [
			s * (0.5 - 0.5 * math.cos(math.tau * i / size)) for i, s in enumerate(samples[start : start + size])
		]
		logs = [math.log(abs(v) ** 2 + 1) for v in alignment._fft(list(map(complex, window)))]
		# Only the frequencies the voice has.
		low, high = 1500 * size // RATE, 9000 * size // RATE
		band = logs[low:high]
		mean = sum(band) / len(band)
		spectrum = [0j] * size
		for i, v in enumerate(band):
			spectrum[low + i] = complex(v - mean) * (1 - math.cos(math.tau * i / len(band))) / len(band)
		levels = [abs(v) for v in alignment._fft(spectrum)]
		# In groups, since the delay may vary a little from one window to the next.
		total = [t + max(levels[i * spread : (i + 1) * spread]) for i, t in enumerate(total)]
	total = total[int(RATE * 0.003) // spread + 1 : int(RATE * 0.2) // spread]
	best = max(total)
	return best / sorted(total)[len(total) // 2], total.index(best) * spread / RATE * 1000 + 3


def main():
	sys.stdout.reconfigure(encoding="utf-8")
	folder = pathlib.Path(sys.argv[1])
	card = sys.argv[2]
	results = json.loads((folder / "results.json").read_text("utf-8"))
	failures = []

	def check(condition, message):
		print("ok  " if condition else "FAIL", message)
		if not condition:
			failures.append(message)

	print(json.dumps({k: v for k, v in results.items() if k != "recordings"}, ensure_ascii=False, indent=1))
	check("error" not in results, "test ran to the end")
	for r in results["recordings"]:
		name = f"{r['source']} {r['channels']} ch{' busy' if r['busy'] else ''}{'' if r['aligned'] else ' not aligned'}"
		check(len(r["files"]) == 1, f"{name}: one file {r['files']}")
		if len(r["files"]) != 1:
			continue
		with wave.open(str(folder / r["files"][0])) as f:
			check((f.getframerate(), f.getnchannels(), f.getsampwidth()) == (RATE, r["channels"], 2), f"{name}: format")
			duration = f.getnframes() / f.getframerate()
			samples = array("h", f.readframes(f.getnframes()))[:: r["channels"]]
		check(abs(duration - r["speechToStop"] - 0.6) < 0.5, f"{name}: duration {duration:.2f} s, speech to stop {r['speechToStop']:.2f} s")
		peak = max(map(abs, samples))
		tone = toneLevel(samples)
		print(f"     peak {peak}, tone {tone:.0f}, first 50 ms peak {max(map(abs, samples[: RATE // 20]))}")
		check(r["lostBlocks"] == 0, f"{name}: {r['lostBlocks']} losses of sound")
		level, delay = repetition(samples)
		print(f"     microphone delay {r['microphoneDelay']} {r['delayMeasures']}, repetition {level:.1f} at {delay:.1f} ms")
		if card == "vbcable" and "Mic" in r["source"]:
			# This microphone hears everything that is played. The two voices have to sound like one.
			# NVDA alone has a level of up to 5, because of the pitch of its voice.
			if not r["aligned"]:
				check(level > 8, f"{name}: without the correction, the voice is repeated")
			elif r["source"] == "nvdaAndMic":
				check(r["microphoneDelay"] is not None, f"{name}: found the delay of the microphone")
				check(level < 6, f"{name}: the voice is not repeated")
		else:
			check(r["microphoneDelay"] is None, f"{name}: no delay")
		if r["source"] == "nvda":
			check(peak > 3500, f"{name}: has speech")
			check(tone < 30, f"{name}: does not have the sound of other programs")
			check(max(map(abs, samples[: RATE // 4])) < 200, f"{name}: starts silent, without beeps")
		# The tone of the other program can only arrive through the microphone or the output, depending on the card.
		elif ("Mic" in r["source"]) if card == "vbcable" else ("computer" in r["source"]):
			check(peak > 3500, f"{name}: has speech")
			check(tone > 300, f"{name}: has the sound of the other program")
	check(results.get("cancelledFiles") == [], "cancelling creates no file")
	check(results.get("recorderAfterError") is False, "recorder is free after an error")
	check((folder / "settings.png").exists(), "settings dialog opened")
	sys.exit(bool(failures))


main()
