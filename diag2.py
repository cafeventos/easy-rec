import sys,time
sys.path.insert(0,"addon/globalPlugins/easyRec")
import wasapi as w
from ctypes import *
from array import array
pid=int(sys.argv[1]); size=w._method(4,c_void_p)
class C(w.Capture): pass
with w.comThread():
    try:
        c=w.Capture.fromMicrophone("",44100,2);time.sleep(.5);print("mic after .5",len(c.read())//4)
    except Exception as e:print("mic",e)
    print("mics",w.listMicrophones())
    c=w.Capture.fromComputer(44100,2);time.sleep(.5);d=c.read();print("computer",len(d)//4,max(map(abs,array("h",d)),default=None))
    c=w.Capture.fromProcess(pid,44100,2);time.sleep(.5);d=c.read();print("process",len(d)//4,max(map(abs,array("h",d)),default=None))
