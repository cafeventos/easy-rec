# Easy Rec: records NVDA and the microphone to WAV files.
# This file is covered by the GNU General Public License, version 2 or later.

"""Sound capture through the Windows Audio Session API (WASAPI), using only ctypes.

It does not depend on compiled libraries, so the same code runs on 32 and 64 bit versions of NVDA.
Every function here must be called from a thread that is inside a L{comThread} block.
"""

import contextlib
import ctypes
import threading
import uuid
from ctypes import HRESULT, POINTER, Structure, byref, c_uint16, c_uint32, c_int64, c_void_p, c_wchar_p
from typing import NamedTuple

GUID_BYTES = ctypes.c_byte * 16


def _guid(text: str):
	return GUID_BYTES.from_buffer_copy(uuid.UUID(text).bytes_le)


CLSID_MMDeviceEnumerator = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
IID_IMMDeviceEnumerator = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
IID_IAudioClient = _guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")
IID_IAudioCaptureClient = _guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317")
IID_IUnknown = _guid("00000000-0000-0000-C000-000000000046")
IID_IAgileObject = _guid("94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90")
IID_ICompletionHandler = _guid("41D949AB-9862-444A-80F6-C261334DA5EB")

CLSCTX_ALL = 23
COINIT_MULTITHREADED = 0
E_NOINTERFACE = 0x80004002 - 0x100000000
RPC_E_CHANGED_MODE = 0x80010106 - 0x100000000
STGM_READ = 0
VT_LPWSTR = 31
VT_BLOB = 65
eRender = 0
eCapture = 1
eConsole = 0
DEVICE_STATE_ACTIVE = 1
AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_STREAMFLAGS_EVENTCALLBACK = 0x00040000
AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
AUDCLNT_BUFFERFLAGS_DATA_DISCONTINUITY = 1
AUDCLNT_BUFFERFLAGS_SILENT = 2
AUDCLNT_BUFFERFLAGS_TIMESTAMP_ERROR = 4
THREAD_PRIORITY_TIME_CRITICAL = 15
VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VAD\\Process_Loopback"
AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1
PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE = 0
#: Size of the Windows buffer, in units of 100 ns. One second, so that a busy NVDA doesn't lose sound.
#: The capture of a process ignores it and uses 30 ms.
BUFFER_DURATION = 10_000_000
ACTIVATION_TIMEOUT = 5

#: Units of 100 ns in a second.
TIME_UNITS = 10_000_000


class WAVEFORMATEX(Structure):
	_pack_ = 1
	_layout_ = "ms"
	_fields_ = (
		("wFormatTag", c_uint16),
		("nChannels", c_uint16),
		("nSamplesPerSec", c_uint32),
		("nAvgBytesPerSec", c_uint32),
		("nBlockAlign", c_uint16),
		("wBitsPerSample", c_uint16),
		("cbSize", c_uint16),
	)


class PROPERTYKEY(Structure):
	_fields_ = (("fmtid", GUID_BYTES), ("pid", c_uint32))


class BLOB(Structure):
	_fields_ = (("cbSize", c_uint32), ("pBlobData", c_void_p))


class _PropVariantValue(ctypes.Union):
	_fields_ = (("pwszVal", c_void_p), ("blob", BLOB))


class PROPVARIANT(Structure):
	_fields_ = (
		("vt", c_uint16),
		("reserved1", c_uint16),
		("reserved2", c_uint16),
		("reserved3", c_uint16),
		("value", _PropVariantValue),
	)


class AUDIOCLIENT_ACTIVATION_PARAMS(Structure):
	_fields_ = (
		("activationType", c_uint32),
		("targetProcessId", c_uint32),
		("processLoopbackMode", c_uint32),
	)


#: Properties that may have the name of a device, from the best to the worst.
DEVICE_NAME_PROPERTIES = (
	# PKEY_Device_FriendlyName, such as "Microphone (Realtek High Definition Audio)".
	PROPERTYKEY(_guid("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14),
	# PKEY_Device_DeviceDesc, such as "Microphone".
	PROPERTYKEY(_guid("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 2),
	# PKEY_DeviceInterface_FriendlyName, such as "Realtek High Definition Audio".
	PROPERTYKEY(_guid("026E516E-B814-414B-83CD-856D6FEF4822"), 2),
)

_ole32 = ctypes.WinDLL("ole32")
_kernel32 = ctypes.WinDLL("kernel32")

_CoInitializeEx = _ole32.CoInitializeEx
_CoInitializeEx.argtypes = (c_void_p, c_uint32)
_CoInitializeEx.restype = HRESULT
_CoUninitialize = _ole32.CoUninitialize
_CoUninitialize.argtypes = ()
_CoUninitialize.restype = None
_CoCreateInstance = _ole32.CoCreateInstance
_CoCreateInstance.argtypes = (c_void_p, c_void_p, c_uint32, c_void_p, c_void_p)
_CoCreateInstance.restype = HRESULT
_CoTaskMemFree = _ole32.CoTaskMemFree
_CoTaskMemFree.argtypes = (c_void_p,)
_CoTaskMemFree.restype = None
_PropVariantClear = _ole32.PropVariantClear
_PropVariantClear.argtypes = (c_void_p,)
_PropVariantClear.restype = HRESULT
_CreateEvent = _kernel32.CreateEventW
_CreateEvent.argtypes = (c_void_p, ctypes.c_int, ctypes.c_int, c_wchar_p)
_CreateEvent.restype = c_void_p
_CloseHandle = _kernel32.CloseHandle
_CloseHandle.argtypes = (c_void_p,)
_CloseHandle.restype = ctypes.c_int

_GetCurrentThread = _kernel32.GetCurrentThread
_GetCurrentThread.argtypes = ()
_GetCurrentThread.restype = c_void_p
_SetThreadPriority = _kernel32.SetThreadPriority
_SetThreadPriority.argtypes = (c_void_p, ctypes.c_int)
_SetThreadPriority.restype = ctypes.c_int

_QueryPerformanceCounter = _kernel32.QueryPerformanceCounter
_QueryPerformanceCounter.argtypes = (c_void_p,)
_QueryPerformanceCounter.restype = ctypes.c_int
_QueryPerformanceFrequency = _kernel32.QueryPerformanceFrequency
_QueryPerformanceFrequency.argtypes = (c_void_p,)
_QueryPerformanceFrequency.restype = ctypes.c_int
_counterFrequency = c_int64()
_QueryPerformanceFrequency(byref(_counterFrequency))


def clock() -> float:
	"""The current time in seconds, in the same clock as the blocks of L{Capture.read}."""
	counter = c_int64()
	_QueryPerformanceCounter(byref(counter))
	return counter.value / _counterFrequency.value


def raiseThreadPriority():
	"""Makes Windows run the current thread as soon as it needs to."""
	_SetThreadPriority(_GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL)


@contextlib.contextmanager
def comThread():
	"""Prepares the current thread for the functions of this module."""
	try:
		_CoInitializeEx(None, COINIT_MULTITHREADED)
	except OSError as e:
		if e.winerror != RPC_E_CHANGED_MODE:
			raise
		# The thread was already prepared in another mode, as is the case of the main thread of NVDA.
		initialized = False
	else:
		initialized = True
	try:
		yield
	finally:
		if initialized:
			_CoUninitialize()


def _method(index: int, *argTypes):
	return ctypes.WINFUNCTYPE(HRESULT, *argTypes)(index, f"method{index}")


def _quickMethod(index: int, *argTypes):
	"""For methods that return immediately. Does not let other threads of NVDA run during the call,
	since a busy one would take several milliseconds to give the turn back.
	"""

	class Prototype(ctypes._CFuncPtr):
		_argtypes_ = argTypes
		_restype_ = HRESULT
		_flags_ = ctypes._FUNCFLAG_STDCALL | ctypes._FUNCFLAG_PYTHONAPI

	return Prototype(index, f"method{index}")


_release = ctypes.WINFUNCTYPE(c_uint32)(2, "Release")
_enumAudioEndpoints = _method(3, c_uint32, c_uint32, c_void_p)
_getDefaultAudioEndpoint = _method(4, c_uint32, c_uint32, c_void_p)
_getDevice = _method(5, c_wchar_p, c_void_p)
_collectionGetCount = _method(3, c_void_p)
_collectionItem = _method(4, c_uint32, c_void_p)
_deviceActivate = _method(3, c_void_p, c_uint32, c_void_p, c_void_p)
_deviceOpenPropertyStore = _method(4, c_uint32, c_void_p)
_deviceGetId = _method(5, c_void_p)
_storeGetValue = _method(5, c_void_p, c_void_p)
_getActivateResult = _method(3, c_void_p, c_void_p)
_clientInitialize = _method(3, c_uint32, c_uint32, c_int64, c_int64, c_void_p, c_void_p)
_clientStart = _method(10)
_clientStop = _method(11)
_clientSetEventHandle = _method(13, c_void_p)
_clientGetService = _method(14, c_void_p, c_void_p)
_captureGetBuffer = _quickMethod(3, c_void_p, c_void_p, c_void_p, c_void_p, c_void_p)
_captureReleaseBuffer = _quickMethod(4, c_uint32)
_captureGetNextPacketSize = _quickMethod(5, c_void_p)


@contextlib.contextmanager
def _owned(pointer: c_void_p):
	"""Releases a COM object at the end of the block."""
	try:
		yield pointer
	finally:
		if pointer:
			_release(pointer)


def _createEnumerator() -> c_void_p:
	enumerator = c_void_p()
	_CoCreateInstance(
		byref(CLSID_MMDeviceEnumerator),
		None,
		CLSCTX_ALL,
		byref(IID_IMMDeviceEnumerator),
		byref(enumerator),
	)
	return enumerator


def _getDeviceName(device: c_void_p) -> str:
	"""Returns an empty string if the device has no name."""
	store = c_void_p()
	_deviceOpenPropertyStore(device, STGM_READ, byref(store))
	with _owned(store):
		for key in DEVICE_NAME_PROPERTIES:
			value = PROPVARIANT()
			try:
				_storeGetValue(store, byref(key), byref(value))
			except OSError:
				continue
			try:
				if value.vt == VT_LPWSTR and value.value.pwszVal:
					name = ctypes.wstring_at(value.value.pwszVal).strip()
					if name:
						return name
			finally:
				_PropVariantClear(byref(value))
	return ""


def listMicrophones() -> list[tuple[str, str]]:
	"""Returns the identifier and the name of each microphone that is connected and enabled.

	The name is empty if Windows doesn't know it.
	"""
	result = []
	with _owned(_createEnumerator()) as enumerator:
		collection = c_void_p()
		_enumAudioEndpoints(enumerator, eCapture, DEVICE_STATE_ACTIVE, byref(collection))
		with _owned(collection):
			count = c_uint32()
			_collectionGetCount(collection, byref(count))
			for index in range(count.value):
				device = c_void_p()
				_collectionItem(collection, index, byref(device))
				with _owned(device):
					idPointer = c_void_p()
					_deviceGetId(device, byref(idPointer))
					deviceId = ctypes.wstring_at(idPointer.value)
					_CoTaskMemFree(idPointer)
					try:
						name = _getDeviceName(device)
					except OSError:
						name = ""
					result.append((deviceId, name))
	return result


def _activateDevice(flow: int, deviceId: str) -> c_void_p:
	with _owned(_createEnumerator()) as enumerator:
		device = c_void_p()
		if deviceId:
			_getDevice(enumerator, deviceId, byref(device))
		else:
			_getDefaultAudioEndpoint(enumerator, flow, eConsole, byref(device))
		with _owned(device):
			client = c_void_p()
			_deviceActivate(device, byref(IID_IAudioClient), CLSCTX_ALL, None, byref(client))
			return client


class _CompletionHandler:
	"""A minimal COM object that receives the notice that the activation has finished.

	Windows calls it from one of its own threads.
	"""

	_QueryInterface = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, c_void_p, POINTER(c_void_p))
	_AddRef = ctypes.WINFUNCTYPE(c_uint32, c_void_p)
	_ActivateCompleted = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, c_void_p)
	_interfaces = tuple(bytes(i) for i in (IID_IUnknown, IID_IAgileObject, IID_ICompletionHandler))
	#: Keeps the objects forever. They are small, and there is no safe moment to free them,
	#: since the last call that Windows makes to an object is still running when its last reference is released.
	_alive: set["_CompletionHandler"] = set()

	def __init__(self):
		self.done = threading.Event()
		self._references = 1
		self._lock = threading.Lock()
		self._callbacks = (
			self._QueryInterface(self._onQueryInterface),
			self._AddRef(self._onAddRef),
			self._AddRef(self._onRelease),
			self._ActivateCompleted(self._onActivateCompleted),
		)
		self._table = (c_void_p * 4)(*(ctypes.cast(c, c_void_p).value for c in self._callbacks))
		self._object = c_void_p(ctypes.addressof(self._table))
		self.pointer = c_void_p(ctypes.addressof(self._object))
		self._alive.add(self)

	def _onQueryInterface(self, this, iid, result):
		if ctypes.string_at(iid, 16) not in self._interfaces:
			result[0] = None
			return E_NOINTERFACE
		result[0] = this
		self._onAddRef(this)
		return 0

	def _onAddRef(self, this):
		with self._lock:
			self._references += 1
			return self._references

	def _onRelease(self, this):
		with self._lock:
			self._references -= 1
			return self._references

	def _onActivateCompleted(self, this, operation):
		self.done.set()
		return 0


def _activateProcessLoopback(processId: int) -> c_void_p:
	params = AUDIOCLIENT_ACTIVATION_PARAMS(
		AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK,
		processId,
		PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE,
	)
	variant = PROPVARIANT(vt=VT_BLOB)
	variant.value.blob = BLOB(ctypes.sizeof(params), ctypes.addressof(params))
	# Missing before Windows 8, which raises AttributeError.
	activate = ctypes.WinDLL("Mmdevapi").ActivateAudioInterfaceAsync
	activate.argtypes = (c_wchar_p, c_void_p, c_void_p, c_void_p, c_void_p)
	activate.restype = HRESULT
	handler = _CompletionHandler()
	operation = c_void_p()
	try:
		activate(
			VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
			byref(IID_IAudioClient),
			byref(variant),
			handler.pointer,
			byref(operation),
		)
		with _owned(operation):
			if not handler.done.wait(ACTIVATION_TIMEOUT):
				raise OSError("Timeout activating the process loopback")
			result = ctypes.c_long()
			client = c_void_p()
			_getActivateResult(operation, byref(result), byref(client))
			if result.value < 0:
				raise ctypes.WinError(result.value)
			return client
	finally:
		handler._onRelease(None)


class Block(NamedTuple):
	data: bytes
	#: When it was captured, according to L{clock}.
	time: float
	#: Whether some sound was lost before it.
	lost: bool


class Capture:
	"""A source of sound, delivered in 16 bit PCM at the requested rate and number of channels."""

	def __init__(self, client: c_void_p, flags: int, rate: int, channels: int):
		self._client = client
		self._capture = c_void_p()
		self._event = None
		self._frameSize = channels * 2
		self._rate = rate
		self._started = False
		#: How many times Windows reported that sound was lost.
		self.lostBlocks = 0
		try:
			waveFormat = WAVEFORMATEX(
				wFormatTag=1,
				nChannels=channels,
				nSamplesPerSec=rate,
				nAvgBytesPerSec=rate * self._frameSize,
				nBlockAlign=self._frameSize,
				wBitsPerSample=16,
			)
			_clientInitialize(
				client,
				AUDCLNT_SHAREMODE_SHARED,
				flags | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY,
				BUFFER_DURATION,
				0,
				byref(waveFormat),
				None,
			)
			if flags & AUDCLNT_STREAMFLAGS_EVENTCALLBACK:
				# The sound is read at regular intervals, but Windows requires the event to exist.
				self._event = _CreateEvent(None, False, False, None)
				_clientSetEventHandle(client, self._event)
			_clientGetService(client, byref(IID_IAudioCaptureClient), byref(self._capture))
			_clientStart(client)
		except Exception:
			self.close()
			raise

	@classmethod
	def fromMicrophone(cls, deviceId: str, rate: int, channels: int) -> "Capture":
		"""@param deviceId: a value from L{listMicrophones}, or an empty string for the Windows default."""
		return cls(_activateDevice(eCapture, deviceId), 0, rate, channels)

	@classmethod
	def fromComputer(cls, rate: int, channels: int) -> "Capture":
		"""Everything that is played on the default output device."""
		return cls(_activateDevice(eRender, ""), AUDCLNT_STREAMFLAGS_LOOPBACK, rate, channels)

	@classmethod
	def fromProcess(cls, processId: int, rate: int, channels: int) -> "Capture":
		"""Only what is played by a process and its child processes. Needs a recent Windows 10 or Windows 11."""
		return cls(
			_activateProcessLoopback(processId),
			AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
			rate,
			channels,
		)

	def read(self) -> list[Block]:
		"""Returns everything that has been captured since the last call."""
		blocks = []
		data = c_void_p()
		frames = c_uint32()
		flags = c_uint32()
		time = c_int64()
		while True:
			_captureGetNextPacketSize(self._capture, byref(frames))
			if not frames.value:
				return blocks
			_captureGetBuffer(self._capture, byref(data), byref(frames), byref(flags), None, byref(time))
			size = frames.value * self._frameSize
			# The first block always has this flag.
			lost = bool(flags.value & AUDCLNT_BUFFERFLAGS_DATA_DISCONTINUITY) and self._started
			if frames.value:
				self._started = True
				self.lostBlocks += lost
				blocks.append(
					Block(
						bytes(size)
						if flags.value & AUDCLNT_BUFFERFLAGS_SILENT
						else ctypes.string_at(data, size),
						clock() - frames.value / self._rate
						if flags.value & AUDCLNT_BUFFERFLAGS_TIMESTAMP_ERROR or not time.value
						else time.value / TIME_UNITS,
						lost,
					),
				)
			_captureReleaseBuffer(self._capture, frames.value)

	def discard(self):
		"""Ignores everything that has been captured until now."""
		self.read()
		self.lostBlocks = 0

	def close(self):
		if self._capture:
			with contextlib.suppress(OSError):
				_clientStop(self._client)
			_release(self._capture)
			self._capture = c_void_p()
		if self._client:
			_release(self._client)
			self._client = c_void_p()
		if self._event:
			_CloseHandle(self._event)
			self._event = None
