import pyaudiowpatch as p,time
from array import array
a=p.PyAudio()
for d in a.get_loopback_device_info_generator():
    got=[]
    def cb(x,n,t,s): got.append(x); return (None,p.paContinue)
    st=a.open(format=p.paInt16,channels=d["maxInputChannels"],rate=int(d["defaultSampleRate"]),input=True,input_device_index=d["index"],stream_callback=cb)
    time.sleep(1);st.close();b=b"".join(got)
    print("control",d["name"],len(b),max(map(abs,array("h",b)),default=None),flush=True)
