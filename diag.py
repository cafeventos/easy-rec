import sys,time,ctypes
from ctypes import *
sys.path.insert(0,"addon/globalPlugins/easyRec")
import wasapi as w
from array import array
def measure(client,flags,fmt,isfloat,label,extra=0):
    cap=c_void_p()
    try:
        w._clientInitialize(client,0,flags,10_000_000,0,fmt,None)
        if flags&0x40000:
            w._clientSetEventHandle(client,w._CreateEvent(None,0,0,None))
        w._clientGetService(client,byref(w.IID_IAudioCaptureClient),byref(cap))
        w._clientStart(client)
        c=w.Capture.__new__(w.Capture);c._client=client;c._capture=cap;c._event=None
        f=cast(fmt,POINTER(w.WAVEFORMATEX))[0];c._frameSize=f.nBlockAlign
        time.sleep(.7);d=c.read();a=array("f" if isfloat else "h",d)
        print(label,"tag",hex(f.wFormatTag),f.nChannels,f.nSamplesPerSec,f.wBitsPerSample,"bytes",len(d),"peak",max(map(abs,a),default=None),flush=True)
        c.close()
    except Exception as e: print(label,"ERR",repr(e),flush=True)
getmix=w._method(8,c_void_p)
def pcm(r,ch): return byref_keep(w.WAVEFORMATEX(1,ch,r,r*ch*2,ch*2,16,0))
keep=[]
def byref_keep(x): keep.append(x); return cast(pointer(x),c_void_p)
with w.comThread():
    en=w._createEnumerator()
    for role in 0,1,2:
        d=c_void_p();w._getDefaultAudioEndpoint(en,0,role,byref(d));p=c_void_p();w._deviceGetId(d,byref(p));print("role",role,w._getDeviceName(d),wstring_at(p.value))
    col=c_void_p();w._enumAudioEndpoints(en,0,1,byref(col));n=c_uint32();w._collectionGetCount(col,byref(n))
    for i in range(n.value):
        dev=c_void_p();w._collectionItem(col,i,byref(dev));name=w._getDeviceName(dev);print("==",name)
        def act():
            c=c_void_p();w._deviceActivate(dev,byref(w.IID_IAudioClient),23,None,byref(c));return c
        c=act();m=c_void_p();getmix(c,byref(m))
        measure(c,0x20000,m,True,"mix")
        measure(act(),0x20000|0x40000,m,True,"mix event")
        measure(act(),0x20000|0x88000000,pcm(48000,2),False,"pcm48 auto")
        measure(act(),0x20000|0x88000000,pcm(44100,2),False,"pcm44 auto")
        measure(act(),0x20000|0x80000000,pcm(44100,2),False,"pcm44 auto noSRC")
        measure(act(),0x20000|0x88000000,pcm(16000,1),False,"pcm16k mono auto")
        measure(act(),0x20000|0x40000|0x88000000,pcm(44100,2),False,"pcm44 auto event")
    c=w.Capture.fromProcess(int(sys.argv[1]),44100,2);time.sleep(.7);d=c.read();print("process tone",len(d),max(map(abs,array("h",d)),default=None))
    w.PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE=1
    c=w.Capture.fromProcess(int(sys.argv[2]),44100,2);time.sleep(.7);d=c.read();print("exclude other",len(d),max(map(abs,array("h",d)),default=None))
