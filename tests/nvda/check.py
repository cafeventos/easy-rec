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


def separation(computer, microphone):
	"""How far the voice in the microphone is from the one of the computer, in frames, along the recording."""
	result = []
	size = alignment.WINDOW
	for start in range(0, len(computer) - size, size // 2):
		if max(map(abs, computer[start : start + size])) > 3500:
			delay, confidence = alignment._measure(
				computer[start : start + size],
				microphone[start : start + size],
				RATE,
			)
			result.append((delay, round(confidence)))
	return result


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
	for index, r in enumerate(results["recordings"]):
		name = f"{r['source']} {r['channels']} ch{' busy' if r['busy'] else ''}{'' if r['aligned'] else ' not aligned'}{' leaky' if r['leaky'] else ''}"
		check(len(r["files"]) == 1, f"{name}: one file {r['files']}")
		if len(r["files"]) != 1:
			continue
		with wave.open(str(folder / r["files"][0])) as f:
			check((f.getframerate(), f.getnchannels(), f.getsampwidth()) == (RATE, r["channels"], 2), f"{name}: format")
			duration = f.getnframes() / f.getframerate()
			samples = array("h", f.readframes(f.getnframes()))[:: r["channels"]]
		# Simulating the leak slows down the analysis of the beeps, and the recording may start later.
		check(abs(duration - r["speechToStop"] - 0.6) < (1 if r["leaky"] else 0.5), f"{name}: duration {duration:.2f} s, speech to stop {r['speechToStop']:.2f} s")
		peak = max(map(abs, samples))
		tone = toneLevel(samples)
		print(f"     peak {peak}, tone {tone:.0f}, first 50 ms peak {max(map(abs, samples[: RATE // 20]))}")
		check(r["lostBlocks"] == 0, f"{name}: {r['lostBlocks']} losses of sound")
		print(f"     microphone delay {r['microphoneDelay']} {r['delayMeasures']}")
		if r["leaky"] and card == "vbcable":
			# The output of this card can't be recorded, so the leak could not be made.
			continue
		if r["leaky"] or (card == "vbcable" and r["source"] == "nvdaAndMic"):
			# The microphone hears everything that is played. The two voices have to sound like one.
			parts = [
				array("h", (folder / f"{index}-{part}.pcm").read_bytes())[:: r["channels"]]
				for part in ("computer", "microphone")
			]
			distances = separation(*parts)
			print(f"     separation of the voices, in frames, and confidence: {distances}")
			# The simulated leak is weaker, so its measures are less certain.
			reliable = [d for d, confidence in distances if confidence > (25 if r["leaky"] else 10)]
			check(len(reliable) >= 4, f"{name}: measured the separation")
			if r["aligned"]:
				check(r["microphoneDelay"] is not None, f"{name}: found the delay of the microphone")
				# Echoes only start to be heard as a second voice after about 5 ms.
				# The clocks of the virtual cards are imprecise, so usually it is less than 1 ms, but not always.
				limit = 3
				check(
					max(map(abs, reliable), default=0) < limit * RATE / 1000,
					f"{name}: the voices are less than {limit} ms apart",
				)
			else:
				check(min(map(abs, reliable), default=0) > 200, f"{name}: without the correction, they are apart")
		elif card == "mtt" or "Mic" not in r["source"]:
			check(r["microphoneDelay"] is None, f"{name}: no delay")
		if r["leaky"]:
			check(peak > 3500, f"{name}: has speech")
		elif r["source"] == "nvda":
			check(peak > 3500, f"{name}: has speech")
			check(tone < 30, f"{name}: does not have the sound of other programs")
			check(max(map(abs, samples[: RATE // 4])) < 200, f"{name}: starts silent, without beeps")
		# The tone of the other program can only arrive through the microphone or the output, depending on the card.
		elif ("Mic" in r["source"]) if card == "vbcable" else ("computer" in r["source"]):
			check(peak > 3500, f"{name}: has speech")
			if r["reduceNoise"]:
				# Before the speech.
				quiet = max(map(abs, samples[RATE // 10 : RATE // 4]))
				check(20 < quiet < previousTone * 0.4, f"{name}: the constant sound is lower, {quiet}")
			else:
				check(tone > 300, f"{name}: has the sound of the other program")
				previousTone = tone
	check(results.get("cancelledFiles") == [], "cancelling creates no file")
	check(results.get("recorderAfterError") is False, "recorder is free after an error")
	check((folder / "settings.png").exists(), "settings dialog opened")
	sys.exit(bool(failures))


main()
