import sys,time,threading,os,winsound,wave,io
sys.path.insert(0,"addon/globalPlugins/easyRec")
import wasapi as w
from ctypes import *
from array import array
qf=c_int64();windll.kernel32.QueryPerformanceFrequency(byref(qf));
def play(delay):
    time.sleep(delay);winsound.PlaySound("addon/globalPlugins/easyRec/beep.wav",winsound.SND_FILENAME)
def read(cap,log,t0):
    d=c_void_p();n=c_uint32();f=c_uint32();dp=c_int64();q=c_int64()
    while True:
        w._captureGetNextPacketSize(cap._capture,byref(n))
        if not n.value:return
        w._captureGetBuffer(cap._capture,byref(d),byref(n),byref(f),byref(dp),byref(q))
        a=array("h",string_at(d,n.value*2)) if not f.value&2 else [0]
        log.append((round((time.perf_counter()-t0)*1e3,1),n.value,f.value,dp.value,round((q.value/1e7-t0)*1e3,2) if q.value else 0,max(map(abs,a))))
        w._captureReleaseBuffer(cap._capture,n.value)
def run(title,keep):
    print("#####",title)
    with w.comThread():
        r=None
        if keep:
            r=w._activateDevice(0,"");f=w.WAVEFORMATEX(1,1,44100,88200,2,16,0)
            w._clientInitialize(r,0,0x88000000,10_000_000,0,byref(f),None)
            rc=c_void_p();w._clientGetService(r,byref(w._guid("F294ACFC-3146-4483-A7BF-ADDCA7C260E2")),byref(rc))
            w._clientStart(r)
        p=w.Capture.fromProcess(os.getpid(),44100,1);m=w.Capture.fromMicrophone("",44100,1)
        P=[];M=[];t0=time.perf_counter()
        for s in(.3,1.0,1.7):threading.Thread(target=play,args=[s]).start()
        while time.perf_counter()-t0<2.4:
            time.sleep(.005);read(p,P,t0);read(m,M,t0)
        for name,L in(("proc",P),("mic",M)):
            print(name,"packets",len(L),"frames",sum(x[1] for x in L),"expected",int(2.4*44100))
            prev=None
            for i,x in enumerate(L):
                loud=x[5]>1500;gap=prev and (x[0]-prev[0]>25 or (x[4] and abs(x[4]-prev[4]-10)>1))
                if i<3 or gap or (loud and not(prev and prev[5]>1500)): print("  ",i,x)
                prev=x
run("plain",False);run("keepalive",True)
