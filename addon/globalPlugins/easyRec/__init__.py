# Easy Rec: records NVDA and the microphone to WAV files.
# This file is covered by the GNU General Public License, version 2 or later.

import os
import threading
import time

import addonHandler
import config
import globalPluginHandler
import globalVars
import gui
import nvwave
import speech
import ui
import wx
from logHandler import log
from scriptHandler import script

from . import recorder, settings

addonHandler.initTranslation()

ADDON_SUMMARY = "Easy Rec"
COUNTDOWN_SECONDS = 3
# It has a sweep of high frequencies, which allows finding the delay of the microphone. See alignment.py.
BEEP_FILE = os.path.join(os.path.dirname(__file__), "beep.wav")


def disableInSecureMode(cls):
	"""Recording must not be possible in the Windows sign-in and other secure screens."""
	return globalPluginHandler.GlobalPlugin if globalVars.appArgs.secure else cls


def formatDuration(seconds: float) -> str:
	minutes, seconds = divmod(round(seconds), 60)
	# Translators: part of the message with the length of a recording.
	secondsText = ngettext("{n} second", "{n} seconds", seconds).format(n=seconds)
	if not minutes:
		return secondsText
	# Translators: part of the message with the length of a recording.
	minutesText = ngettext("{n} minute", "{n} minutes", minutes).format(n=minutes)
	# Translators: the length of a recording, as in "2 minutes and 10 seconds".
	return _("{minutes} and {seconds}").format(minutes=minutesText, seconds=secondsText)


@disableInSecureMode
class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	scriptCategory = ADDON_SUMMARY

	def __init__(self):
		super().__init__()
		self._recorder: recorder.Recorder | None = None
		self._terminating = False
		config.conf.spec[settings.CONFIG_SECTION] = settings.CONFIG_SPEC
		gui.settingsDialogs.NVDASettingsDialog.categoryClasses.append(settings.EasyRecPanel)
		self._createMenu()

	def _createMenu(self):
		sysTrayIcon = gui.mainFrame.sysTrayIcon
		menu = wx.Menu()
		for label, handler in (
			# Translators: item of the Easy Rec menu.
			(_("&Start or stop recording"), self._onToggleMenu),
			# Translators: item of the Easy Rec menu.
			(_("&Open recordings folder"), self._onOpenFolderMenu),
			# Translators: item of the Easy Rec menu.
			(_("S&ettings..."), self._onSettingsMenu),
		):
			sysTrayIcon.Bind(wx.EVT_MENU, handler, menu.Append(wx.ID_ANY, label))
		self._menuItem = sysTrayIcon.toolsMenu.AppendSubMenu(menu, ADDON_SUMMARY)

	def terminate(self):
		self._terminating = True
		if self._recorder:
			self._recorder.stop()
			self._recorder.join(timeout=3)
		gui.settingsDialogs.NVDASettingsDialog.categoryClasses.remove(settings.EasyRecPanel)
		try:
			gui.mainFrame.sysTrayIcon.toolsMenu.Remove(self._menuItem)
		except (AttributeError, RuntimeError):
			# The menu was already destroyed, because NVDA is exiting.
			log.debug("Easy Rec: menu already destroyed")
		super().terminate()

	@script(
		# Translators: description of a command, shown in the Input Gestures dialog.
		description=_("Starts or stops a recording"),
		gesture="kb:NVDA+shift+g",
		allowInSleepMode=True,
		speakOnDemand=True,
	)
	def script_toggleRecording(self, gesture):
		self.toggleRecording()

	@script(
		# Translators: description of a command, shown in the Input Gestures dialog.
		description=_("Opens the Easy Rec settings"),
	)
	def script_openSettings(self, gesture):
		wx.CallAfter(self._onSettingsMenu, None)

	@script(
		# Translators: description of a command, shown in the Input Gestures dialog.
		description=_("Opens the recordings folder"),
	)
	def script_openFolder(self, gesture):
		wx.CallAfter(self._onOpenFolderMenu, None)

	def _onToggleMenu(self, evt):
		self.toggleRecording()

	def _onSettingsMenu(self, evt):
		gui.mainFrame.popupSettingsDialog(gui.settingsDialogs.NVDASettingsDialog, settings.EasyRecPanel)

	def _onOpenFolderMenu(self, evt):
		folder = settings.getFolder()
		try:
			os.makedirs(folder, exist_ok=True)
			os.startfile(folder)
		except OSError:
			log.exception("Easy Rec: could not open the recordings folder")
			# Translators: error message. {folder} is the path of the recordings folder.
			ui.message(_("Could not open the folder {folder}").format(folder=folder))

	def toggleRecording(self):
		if self._recorder:
			self._recorder.stop()
			return
		conf = config.conf[settings.CONFIG_SECTION]
		# Translators: start of the name of the recorded files, which is followed by the date and time.
		prefix = _("Recording")
		fileName = f"{prefix} {time.strftime('%Y-%m-%d %H-%M-%S')}.wav"
		options = recorder.Options(
			source=conf["source"],
			microphone=conf["microphone"],
			channels=2 if conf["stereo"] else 1,
			countdown=COUNTDOWN_SECONDS if conf["countdown"] else 0,
			reduceNoise=conf["reduceNoise"],
			path=os.path.join(settings.getFolder(), fileName),
		)
		self._recorder = recorder.Recorder(
			options,
			onBeep=self._beep,
			onRecording=self._silenceSpeech,
			onFinished=lambda duration, error: wx.CallAfter(
				self._onFinished,
				options,
				duration,
				error,
			),
		)
		self._recorder.start()

	def _beep(self):
		"""Called by the recording thread, which can't wait for the sound device to be opened."""
		threading.Thread(target=nvwave.playWaveFile, args=[BEEP_FILE], daemon=True).start()

	def _silenceSpeech(self):
		"""Called by the recording thread, so that the recording doesn't start in the middle of a sentence."""
		wx.CallAfter(speech.cancelSpeech)

	def _onFinished(self, options: recorder.Options, duration: float, error: Exception | None):
		log.info(
			f"Easy Rec: {duration:.2f} seconds recorded, {self._recorder.lostBlocks} losses of sound, "
			f"microphone delay {self._recorder.microphoneDelay} frames, "
			f"measures {[(d, round(c, 1)) for d, c in self._recorder.delayMeasures]}, {options}",
		)
		self._recorder = None
		if self._terminating:
			return
		if error:
			log.error("Easy Rec: recording failed", exc_info=error)
			self._reportError(options, duration, error)
		elif duration:
			ui.message(
				# Translators: reported when a recording ends.
				_("Recording saved, {duration}. {fileName}").format(
					duration=formatDuration(duration),
					fileName=os.path.basename(options.path),
				),
			)
		else:
			# Translators: reported when the recording is stopped during the countdown.
			ui.message(_("Recording cancelled"))

	def _reportError(self, options: recorder.Options, duration: float, error: Exception):
		if isinstance(error, recorder.NvdaCaptureError):
			message = _(
				# Translators: error message.
				"This version of Windows could not record only the sound of NVDA. "
				"In the Easy Rec settings, choose one of the options that record all the sounds of the computer.",
			)
		elif isinstance(error, recorder.MicrophoneError):
			message = _(
				# Translators: error message.
				"Could not open the microphone. Check that it is connected, that it is the one chosen in the "
				"Easy Rec settings, and that Windows allows desktop apps to use the microphone, "
				"in Settings, Privacy and security, Microphone.",
			)
		elif duration:
			message = _(
				# Translators: error message.
				"The recording was interrupted. An audio device may have been disconnected, or the disk may be full. "
				"What was recorded until then, {duration}, was saved in {path}",
			).format(duration=formatDuration(duration), path=options.path)
		else:
			message = _(
				# Translators: error message. {path} is the file that would be recorded.
				"Could not start the recording. Check the audio devices and whether it is possible to save in {path}",
			).format(path=options.path)
		settings.showError(message, gui.mainFrame)
