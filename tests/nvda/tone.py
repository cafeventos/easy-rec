"""Plays a continuous 1 kHz tone, to represent another program making sound."""

import io
import math
import os
import struct
import time
import wave
import winsound

buffer = io.BytesIO()
with wave.open(buffer, "wb") as f:
	f.setnchannels(1)
	f.setsampwidth(2)
	f.setframerate(48000)
	f.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(math.tau * i / 48))) for i in range(48000 * 5)))
open("tone.wav", "wb").write(buffer.getvalue())
winsound.PlaySound("tone.wav", winsound.SND_FILENAME | winsound.SND_LOOP | winsound.SND_ASYNC)
# The last tests need silence.
flag = os.path.join(os.environ["EASYREC_TEST_OUTPUT"], "stop.flag")
for _i in range(600):
	if os.path.exists(flag):
		break
	time.sleep(1)
winsound.PlaySound(None, 0)
