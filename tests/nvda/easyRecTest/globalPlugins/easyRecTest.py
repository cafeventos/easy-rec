"""Uses Easy Rec inside a running NVDA, as a person would, and writes what happened to a folder.

Runs only in the automated tests. The results are checked by check.py.
"""

import json
import os
import threading
import time
import traceback
from array import array

import config
import core
import globalPluginHandler
import gui
import inputCore
import speech
import wx
from keyboardHandler import KeyboardInputGesture
from logHandler import log

OUTPUT = os.environ["EASYREC_TEST_OUTPUT"]
SENTENCE = "Este é um teste de gravação do NVDA, falando uma frase longa para o tutorial."


def onMain(function):
	"""Runs a function in the main thread of NVDA and returns its result."""
	done = threading.Event()
	result = []

	def run():
		try:
			result.append(function())
		except Exception:
			log.exception("easyRecTest")
			result.append(None)
		done.set()

	wx.CallAfter(run)
	done.wait(30)
	return result[0]


def screenshot(window, path):
	rect = window.GetScreenRect()
	bitmap = wx.Bitmap(rect.width, rect.height)
	target = wx.MemoryDC(bitmap)
	target.Blit(0, 0, rect.width, rect.height, wx.ScreenDC(), rect.x, rect.y)
	target.SelectObject(wx.NullBitmap)
	bitmap.SaveFile(path, wx.BITMAP_TYPE_PNG)


class LeakyMicrophone:
	"""A real microphone to which the sound of the computer is added, later and weaker, as with some headsets."""

	RATE = 44100
	DELAY = 0.06
	VOLUME = 0.08

	def __init__(self, microphone, computer, channels):
		self._microphone = microphone
		self._computer = computer
		self._channels = channels
		self._origin = None
		self._position = 0
		self._leak = {}
		self._leakEnd = 0

	@property
	def lostBlocks(self):
		return self._microphone.lostBlocks

	def _index(self, moment):
		return round((moment - self._origin) * self.RATE) * self._channels

	def read(self):
		result = []
		blocks = self._microphone.read()
		if blocks and self._origin is None:
			self._origin = blocks[0].time
		if self._origin is None:
			return blocks
		for block in self._computer.read():
			start = self._index(block.time + self.DELAY)
			if abs(start - self._leakEnd) < 0.02 * self.RATE * self._channels:
				# The times are imprecise, but a real leak has no cuts.
				start = self._leakEnd
			samples = array("h", block.data)
			self._leakEnd = start + len(samples)
			self._leak.update(enumerate(samples, start))
		for block in blocks:
			samples = array("h", block.data)
			# The times are imprecise, but the sound of a microphone is continuous.
			start = self._position
			self._position += len(samples)
			data = array(
				"h",
				[
					max(-32768, min(32767, s + int(self._leak.pop(i, 0) * self.VOLUME)))
					for i, s in enumerate(samples, start)
				],
			)
			result.append(block._replace(data=data.tobytes()))
		return result

	def discard(self):
		self.read()

	def close(self):
		self._microphone.close()
		self._computer.close()


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	def __init__(self):
		super().__init__()
		self.results = {"recordings": [], "spoken": []}
		try:
			from speech.extensions import pre_speech
		except ImportError:
			# Before NVDA 2024.2.
			pass
		else:
			pre_speech.register(self.onSpeech)
			self._preSpeech = pre_speech
		core.postNvdaStartup.register(self.onStartup)

	def onSpeech(self, speechSequence):
		self.results["spoken"].append(" ".join(i for i in speechSequence if isinstance(i, str)))

	def onStartup(self):
		threading.Thread(target=self.run, daemon=True).start()

	def run(self):
		try:
			self.test()
		except Exception:
			self.results["error"] = traceback.format_exc()
		with open(os.path.join(OUTPUT, "results.json"), "w", encoding="utf-8") as f:
			json.dump(self.results, f, ensure_ascii=False, indent=1)
		wx.CallAfter(core.triggerNVDAExit)

	def press(self):
		onMain(lambda: inputCore.manager.executeGesture(KeyboardInputGesture.fromName("NVDA+shift+g")))

	def test(self):
		import sys

		easyRec = next(
			p for p in globalPluginHandler.runningPlugins if type(p).__module__ == "globalPlugins.easyRec"
		)
		settings = sys.modules["globalPlugins.easyRec.settings"]
		wasapi = sys.modules["globalPlugins.easyRec.wasapi"]
		with wasapi.comThread():
			self.results["microphones"] = wasapi.listMicrophones()
		alignment = sys.modules["globalPlugins.easyRec.alignment"]
		chooseDelay = alignment.chooseDelay
		recorder = sys.modules["globalPlugins.easyRec.recorder"]
		addClipped = recorder.addClipped
		blocks = []

		def spy(computer, microphone):
			blocks.append((computer, microphone))
			return addClipped(computer, microphone)

		recorder.addClipped = spy
		conf = config.conf["easyRec"]
		conf["folder"] = OUTPUT
		time.sleep(3)
		cases = [
			("nvda", True, True, False, True),
			("nvda", False, False, False, True),
			("nvda", True, True, True, True),
			("nvdaAndMic", True, True, False, True),
			("nvdaAndMic", False, True, True, True),
			# To confirm that the voice would be repeated without the correction.
			("nvdaAndMic", False, True, False, False),
			("computer", True, True, False, True),
			("computerAndMic", False, False, False, True),
			# From here on there are no other sounds, and the microphone has a leak.
			("computerAndMic", False, True, False, True),
			("computerAndMic", True, True, False, True),
			("computerAndMic", False, False, False, True),
			("nvdaAndMic", False, True, False, True),
			("nvdaAndMic", False, False, False, True),
		]
		fromMicrophone = wasapi.Capture.fromMicrophone

		def fromLeakyMicrophone(deviceId, rate, channels):
			return LeakyMicrophone(
				fromMicrophone(deviceId, rate, channels),
				wasapi.Capture.fromComputer(rate, channels),
				channels,
			)

		for caseIndex, (source, stereo, countdown, busy, aligned) in enumerate(cases):
			leaky = caseIndex >= 8
			if caseIndex == 8:
				open(os.path.join(OUTPUT, "stop.flag"), "w").close()
				wasapi.Capture.fromMicrophone = fromLeakyMicrophone
				time.sleep(3)
			alignment.chooseDelay = chooseDelay if aligned else lambda measures: None
			conf["source"], conf["stereo"], conf["countdown"] = source, stereo, countdown
			# The tone of the other program is constant, so it is considered noise.
			conf["reduceNoise"] = reduceNoise = leaky or caseIndex == 4
			before = set(os.listdir(OUTPUT))
			blocks.clear()
			self.press()
			time.sleep(3.6 if countdown else 1.2)
			sentAt = time.perf_counter()
			onMain(lambda: speech.speakMessage(SENTENCE))
			if busy:
				# Keeps the main thread of NVDA occupied, as when it reads a large page.
				for _i in range(8):
					onMain(lambda: [str(i) for i in range(1_500_000)])
			time.sleep(max(sentAt + 4 - time.perf_counter(), 0))
			lastRecorder = easyRec._recorder
			self.press()
			stoppedAt = time.perf_counter()
			for _i in range(100):
				if not easyRec._recorder:
					break
				time.sleep(0.05)
			time.sleep(2)
			# What was mixed, separately, to check whether the two are together.
			for index, name in enumerate(("computer", "microphone")):
				path = os.path.join(OUTPUT, f"{len(self.results['recordings'])}-{name}.pcm")
				if blocks:
					with open(path, "wb") as f:
						f.write(b"".join(b[index] for b in blocks))
			self.results["recordings"].append(
				{
					"source": source,
					"busy": busy,
					"aligned": aligned,
					"leaky": leaky,
					"reduceNoise": reduceNoise,
					"lostBlocks": lastRecorder.lostBlocks,
					"microphoneDelay": lastRecorder.microphoneDelay,
					"delayMeasures": lastRecorder.delayMeasures,
					"channels": 2 if stereo else 1,
					"files": sorted(f for f in set(os.listdir(OUTPUT)) - before if f.endswith(".wav")),
					"speechToStop": stoppedAt - sentAt,
				},
			)
		wasapi.Capture.fromMicrophone = fromMicrophone
		# Pressing the shortcut during the countdown cancels the recording.
		conf["countdown"] = True
		before = set(os.listdir(OUTPUT))
		self.press()
		time.sleep(1.5)
		self.press()
		time.sleep(2)
		self.results["cancelledFiles"] = sorted(set(os.listdir(OUTPUT)) - before)
		# A microphone that does not exist: the error must be shown, and nothing recorded.
		conf["source"] = "nvdaAndMic"
		conf["microphone"] = "{0.0.1.00000000}.{00000000-0000-0000-0000-000000000000}"
		conf["microphoneName"] = "Headset antigo"
		self.press()
		time.sleep(3)
		wx.CallAfter(self.saveErrorAndClose)
		time.sleep(2)
		self.results["recorderAfterError"] = easyRec._recorder is not None
		conf["microphone"] = conf["microphoneName"] = conf["folder"] = ""
		conf["stereo"] = conf["reduceNoise"] = True
		wx.CallAfter(easyRec._onSettingsMenu, None)
		time.sleep(4)
		onMain(self.saveSettingsDialog)
		time.sleep(2)
		self.results["defaultFolder"] = settings.getFolder()

	def saveErrorAndClose(self):
		import winUser

		window = winUser.getForegroundWindow()
		self.results["errorTitle"] = winUser.getWindowText(window)
		winUser.user32.PostMessageW(window, 0x10, 0, 0)

	def saveSettingsDialog(self):
		dialog = next(
			w for w in wx.GetTopLevelWindows() if isinstance(w, gui.settingsDialogs.NVDASettingsDialog)
		)
		dialog.Raise()
		dialog.Update()
		screenshot(dialog, os.path.join(OUTPUT, "settings.png"))
		panel = dialog.currentCategory
		self.results["panel"] = [
			{
				"type": type(w).__name__,
				"label": w.GetLabel(),
				"enabled": w.IsEnabled(),
				"value": w.GetStringSelection() if isinstance(w, wx.Choice) else getattr(w, "Value", None),
				"options": w.GetStrings() if isinstance(w, wx.Choice) else None,
			}
			for w in panel.GetChildren()
		]
		wx.CallAfter(dialog.onOk, wx.CommandEvent())
