import sys,time
sys.path.insert(0,"addon/globalPlugins/easyRec")
import wasapi as w
from ctypes import *
from array import array
pid=int(sys.argv[1]); size=w._method(4,c_void_p)
class C(w.Capture): pass
with w.comThread():
    for dur in (200000,10_000_000,20_000_000):
        for fl,n in ((0x20000,"loop"),(0x60000,"loop+event")):
            for conv in (0x88000000,0):
                try:
                    cl=w._activateProcessLoopback(pid);f=w.WAVEFORMATEX(1,2,44100,44100*4,4,16,0);cap=c_void_p()
                    w._clientInitialize(cl,0,fl|conv,dur,0,byref(f),None)
                    if fl&0x40000:w._clientSetEventHandle(cl,w._CreateEvent(None,0,0,None))
                    b=c_uint32()
                    try:size(cl,byref(b));bs=b.value
                    except OSError as e:bs=repr(e)
                    w._clientGetService(cl,byref(w.IID_IAudioCaptureClient),byref(cap));w._clientStart(cl)
                    c=C.__new__(C);c._client=cl;c._capture=cap;c._event=None;c._frameSize=4
                    time.sleep(.5);r=[len(c.read())//4]
                    for s in (.02,.05,.1,.3,.8):time.sleep(s);r.append(len(c.read())//4)
                    t=time.perf_counter();tot=0
                    while time.perf_counter()-t<1:time.sleep(.02);tot+=len(c.read())//4
                    print(dur,n,hex(conv),"buffer",bs,"frames after .5 .02 .05 .1 .3 .8:",r,"1s polled",tot,flush=True);c.close()
                except Exception as e:print(dur,n,hex(conv),"ERR",repr(e),flush=True)
    try:
        c=w.Capture.fromMicrophone("",44100,2);time.sleep(.5);print("mic after .5",len(c.read())//4)
    except Exception as e:print("mic",e)
    print("mics",w.listMicrophones())
    c=w.Capture.fromComputer(44100,2);time.sleep(.5);d=c.read();print("computer",len(d)//4,max(map(abs,array("h",d)),default=None))
