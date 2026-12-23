import sys,time,threading,os,winsound
sys.path.insert(0,"addon/globalPlugins/easyRec")
import wasapi as w, winreg
from ctypes import *
def play(): winsound.PlaySound("addon/globalPlugins/easyRec/beep.wav",winsound.SND_FILENAME)
T=time.time();n=0
while time.time()-T<40:
    with w.comThread():
        L=[]
        try:
            L.append(w.Capture.fromProcess(os.getpid(),44100,1));L.append(w.Capture.fromMicrophone("",44100,1))
            th=threading.Thread(target=play);th.start()
            e=time.time()+.25
            while time.time()<e:
                time.sleep(.005);[c.read() for c in L]
            th.join()
        finally:[c.close() for c in L]
    n+=1
print("cycles without crash",n)
with w.comThread(): print("mics",w.listMicrophones())
base=r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture"
k=winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,base)
print(winreg.QueryInfoKey(k)[0],"capture endpoints")
with w.comThread():
    en=w._createEnumerator();d=c_void_p();w._getDefaultAudioEndpoint(en,1,0,byref(d))
    for key in w.DEVICE_NAME_PROPERTIES:
        old=w.DEVICE_NAME_PROPERTIES;w.DEVICE_NAME_PROPERTIES=(key,);print(key.pid,repr(w._getDeviceName(d)));w.DEVICE_NAME_PROPERTIES=old
