# Easy Rec: records NVDA and the microphone to WAV files.
# This file is covered by the GNU General Public License, version 2 or later.

import os

import addonHandler
import config
import gui
import wx
from gui import guiHelper
from gui.settingsDialogs import SettingsPanel
from logHandler import log
from shlobj import SHGetKnownFolderPath

from . import recorder, wasapi

addonHandler.initTranslation()

CONFIG_SECTION = "easyRec"
CONFIG_SPEC = {
	"source": (
		f"option({recorder.SOURCE_NVDA}, {recorder.SOURCE_NVDA_MIC}, "
		f"{recorder.SOURCE_COMPUTER}, {recorder.SOURCE_COMPUTER_MIC}, default={recorder.SOURCE_NVDA})"
	),
	# Empty means the Windows default.
	"microphone": 'string(default="")',
	"microphoneName": 'string(default="")',
	"sampleRate": 'option("44100", "16000", default="44100")',
	"stereo": "boolean(default=True)",
	"countdown": "boolean(default=True)",
	# Empty means the default folder.
	"folder": 'string(default="")',
}
FOLDERID_DOCUMENTS = "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"


def getFolder() -> str:
	"""Returns the folder where the recordings are saved."""
	return config.conf[CONFIG_SECTION]["folder"] or os.path.join(
		SHGetKnownFolderPath(FOLDERID_DOCUMENTS),
		"Easy Rec",
	)


class EasyRecPanel(SettingsPanel):
	title = "Easy Rec"

	def makeSettings(self, settingsSizer):
		conf = config.conf[CONFIG_SECTION]
		helper = guiHelper.BoxSizerHelper(self, sizer=settingsSizer)

		self._sources = (
			# Translators: option of what to record.
			(recorder.SOURCE_NVDA, _("Only NVDA")),
			# Translators: option of what to record.
			(recorder.SOURCE_NVDA_MIC, _("NVDA and microphone")),
			# Translators: option of what to record.
			(recorder.SOURCE_COMPUTER, _("All the sounds of the computer")),
			# Translators: option of what to record.
			(recorder.SOURCE_COMPUTER_MIC, _("All the sounds of the computer and microphone")),
		)
		self._sourceChoice = helper.addLabeledControl(
			# Translators: label of a setting.
			_("&What to record:"),
			wx.Choice,
			choices=[label for _source, label in self._sources],
		)
		self._sourceChoice.SetSelection([s for s, _label in self._sources].index(conf["source"]))
		self._sourceChoice.Bind(wx.EVT_CHOICE, self._onSourceChange)

		self._microphones = self._getMicrophones(conf["microphone"], conf["microphoneName"])
		self._microphoneChoice = helper.addLabeledControl(
			# Translators: label of a setting.
			_("&Microphone:"),
			wx.Choice,
			choices=[name for _id, name in self._microphones],
		)
		self._microphoneChoice.SetSelection([m for m, _name in self._microphones].index(conf["microphone"]))

		self._rates = (
			# Translators: option of sound quality.
			("44100", _("44.1 kHz, 16 bits (best quality)")),
			# Translators: option of sound quality.
			("16000", _("16 kHz, 16 bits (smaller file)")),
		)
		self._rateChoice = helper.addLabeledControl(
			# Translators: label of a setting.
			_("Sound &quality:"),
			wx.Choice,
			choices=[label for _rate, label in self._rates],
		)
		self._rateChoice.SetSelection([r for r, _label in self._rates].index(conf["sampleRate"]))

		self._channelsChoice = helper.addLabeledControl(
			# Translators: label of a setting.
			_("&Channels:"),
			wx.Choice,
			# Translators: options of channels.
			choices=[_("Mono"), _("Stereo")],
		)
		self._channelsChoice.SetSelection(int(conf["stereo"]))

		self._countdownCheckBox = helper.addItem(
			# Translators: label of a setting.
			wx.CheckBox(self, label=_("Wait &3 seconds before recording, with one beep per second")),
		)
		self._countdownCheckBox.SetValue(conf["countdown"])

		folderHelper = helper.addItem(
			guiHelper.BoxSizerHelper(self, orientation=wx.HORIZONTAL),
			flag=wx.EXPAND,
		)
		self._folderEdit = folderHelper.addLabeledControl(
			# Translators: label of a setting.
			_("Save recordings in this &folder:"),
			wx.TextCtrl,
			value=getFolder(),
			size=self.scaleSize((300, -1)),
		)
		# Translators: button that opens a dialog to choose the recordings folder.
		browseButton = folderHelper.addItem(wx.Button(self, label=_("&Browse...")))
		browseButton.Bind(wx.EVT_BUTTON, self._onBrowse)

		self._onSourceChange(None)

	def _getMicrophones(self, savedId: str, savedName: str) -> list[tuple[str, str]]:
		# Translators: option of microphone.
		result = [("", _("Windows default"))]
		try:
			with wasapi.comThread():
				result += wasapi.listMicrophones()
		except OSError:
			log.exception("Easy Rec: could not list the microphones")
		if savedId not in (m for m, _name in result):
			# Translators: a microphone that was chosen before but is not connected now.
			result.append((savedId, _("{name} (disconnected)").format(name=savedName)))
		return result

	def _onSourceChange(self, evt):
		source = self._sources[self._sourceChoice.GetSelection()][0]
		self._microphoneChoice.Enable(source in (recorder.SOURCE_NVDA_MIC, recorder.SOURCE_COMPUTER_MIC))

	def _onBrowse(self, evt):
		with wx.DirDialog(
			self,
			# Translators: title of a dialog.
			_("Choose the recordings folder"),
			defaultPath=self._folderEdit.GetValue(),
		) as dialog:
			if dialog.ShowModal() == wx.ID_OK:
				self._folderEdit.SetValue(dialog.GetPath())

	def isValid(self) -> bool:
		folder = self._folderEdit.GetValue().strip()
		if folder and not os.path.isabs(folder):
			gui.messageBox(
				# Translators: error message.
				_("Type the full path of the recordings folder, such as C:\\Recordings"),
				# Translators: title of the error message.
				_("Easy Rec error"),
				wx.OK | wx.ICON_ERROR,
				self,
			)
			self._folderEdit.SetFocus()
			return False
		return super().isValid()

	def onSave(self):
		conf = config.conf[CONFIG_SECTION]
		conf["source"] = self._sources[self._sourceChoice.GetSelection()][0]
		microphoneId, microphoneName = self._microphones[self._microphoneChoice.GetSelection()]
		if microphoneId != conf["microphone"]:
			conf["microphone"] = microphoneId
			conf["microphoneName"] = microphoneName
		conf["sampleRate"] = self._rates[self._rateChoice.GetSelection()][0]
		conf["stereo"] = bool(self._channelsChoice.GetSelection())
		conf["countdown"] = self._countdownCheckBox.GetValue()
		folder = self._folderEdit.GetValue().strip()
		if folder != getFolder():
			conf["folder"] = folder
