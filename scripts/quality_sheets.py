#!/usr/bin/env python3
import os, re, shlex, subprocess, sys, time, xml.etree.ElementTree as ET
OUT=sys.argv[1] if len(sys.argv)>1 else "results/quality-sheets"
os.makedirs(OUT,exist_ok=True)
def sh(*a,timeout=90):
    r=subprocess.run(a,capture_output=True,text=True,timeout=timeout); return r.stdout+r.stderr
def adb(*a,timeout=90): return sh("adb",*a,timeout=timeout)
def shot(name):
    adb("shell","screencap","-p","/sdcard/shot.png"); adb("pull","/sdcard/shot.png",os.path.join(OUT,name+".png")); print("shot",name,flush=True)
def dump():
    adb("shell","uiautomator","dump","/sdcard/ui.xml"); adb("pull","/sdcard/ui.xml",os.path.join(OUT,"ui.xml"))
    try: return ET.parse(os.path.join(OUT,"ui.xml")).getroot()
    except Exception as e: print("dump fail",e); return None
def nodes(root):
    out=[]
    if root is None: return out
    for n in root.iter("node"):
        m=re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]",n.get("bounds") or "")
        if m: out.append(((n.get("text") or "").strip(),(n.get("content-desc") or "").strip(),(int(m.group(1))+int(m.group(3)))//2,(int(m.group(2))+int(m.group(4)))//2))
    return out
def texts(root): return [t for t,d,x,y in nodes(root) if t]
def tap(x,y,wait=1.2): adb("shell","input","tap",str(x),str(y)); time.sleep(wait)
def tap_match(root,needles,wait=1.5):
    for needle in needles:
        for t,d,x,y in nodes(root):
            if needle.lower()==t.lower() or needle.lower()==d.lower() or needle.lower() in t.lower():
                print("tap",needle,"->",t,d,x,y,flush=True); tap(x,y,wait); return True
    print("not found",needles,"texts",texts(root)[:40],flush=True); return False
def dismiss():
    for _ in range(3):
        root=dump()
        if tap_match(root,["GOT IT"],1): continue
        break
def launch(extra):
    adb("shell","am","force-stop","com.spytube.app"); time.sleep(1)
    cmd="am start -n com.spytube.app/.PlayerActivity "+extra
    print(adb("shell",cmd),flush=True); time.sleep(4); dismiss()
def reveal():
    for _ in range(4):
        root=dump()
        if any(t in ("Quality","Audio & Subtitles","Episodes") or t.startswith("Speed") for t in texts(root)):
            return root
        tap(1200,540,1.2)
    return dump()
def open_sheet(name,needles):
    root=reveal(); ok=tap_match(root,needles,2.5); time.sleep(2); shot(name); print(name,"texts",texts(dump())[:50],flush=True)
    adb("shell","input","keyevent","4"); time.sleep(1.5); return ok
def main():
    print(adb("shell","getprop","ro.build.version.sdk"),flush=True)
    print(adb("root"),flush=True); time.sleep(3); adb("wait-for-device")
    for p in ["android.permission.POST_NOTIFICATIONS","android.permission.BLUETOOTH_CONNECT","android.permission.NEARBY_WIFI_DEVICES"]:
        adb("shell","pm","grant","com.spytube.app",p)
    adb("shell","mkdir","-p","/sdcard/Android/data/com.spytube.app/files")
    print(adb("push","/tmp/color.mp4","/sdcard/Android/data/com.spytube.app/files/color.mp4",timeout=120),flush=True)
    adb("shell","chmod","-R","777","/sdcard/Android/data/com.spytube.app")
    local="--es localUri file:///sdcard/Android/data/com.spytube.app/files/color.mp4"
    launch("--es title "+shlex.quote("Deadpool & Wolverine")+" --es tmdbId 533535 "+local)
    time.sleep(6); shot("playing-colorful")
    open_sheet("quality-colorful",["Auto","Quality"])
    open_sheet("audio-colorful",["Audio & Subtitles","Audio"])
    open_sheet("speed-colorful",["Speed (1x)","Speed"])
    open_sheet("cast-colorful",["Cast to TV"])
    launch("--es title Wednesday --es tmdbId 119051 --ez isTv true --ei season 1 --ei episode 1 "+local)
    time.sleep(8); shot("playing-tv-colorful")
    open_sheet("episodes-colorful",["Episodes"])
    # Real provider rows over live video
    launch("--es title "+shlex.quote("Deadpool & Wolverine")+" --es tmdbId 533535")
    for i in range(18):
        time.sleep(5); dismiss(); root=dump(); print("real wait",i,texts(root)[:20],flush=True)
        log=adb("logcat","-d","-t","300")
        if "playing=true" in log: break
    shot("playing-real")
    open_sheet("quality-real",["Auto","Quality","1080p"])
    with open(os.path.join(OUT,"logcat.txt"),"w") as f: f.write(adb("logcat","-d",timeout=120))
    print("done",flush=True)
if __name__=="__main__": main()
