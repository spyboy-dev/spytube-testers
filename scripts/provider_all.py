#!/usr/bin/env python3
import os, re, shlex, subprocess, sys, time, xml.etree.ElementTree as ET, json
OUT=sys.argv[1] if len(sys.argv)>1 else "results/provider-all"
os.makedirs(OUT,exist_ok=True)
RESULTS=[]
def sh(*a,timeout=90):
    r=subprocess.run(a,capture_output=True,text=True,timeout=timeout); return r.stdout+r.stderr
def adb(*a,timeout=90): return sh("adb",*a,timeout=timeout)
def shot(n):
    adb("shell","screencap","-p","/sdcard/shot.png"); adb("pull","/sdcard/shot.png",os.path.join(OUT,n+".png")); print("shot",n,flush=True)
def dump():
    adb("shell","uiautomator","dump","/sdcard/ui.xml"); adb("pull","/sdcard/ui.xml",os.path.join(OUT,"ui.xml"))
    try: return ET.parse(os.path.join(OUT,"ui.xml")).getroot()
    except Exception as e: print("dump fail",e); return None
def nodes(root):
    out=[]
    if root is None: return out
    for n in root.iter("node"):
        t=(n.get("text") or "").strip(); d=(n.get("content-desc") or "").strip(); b=n.get("bounds") or ""
        m=re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]",b)
        if m: out.append((t,d,(int(m.group(1))+int(m.group(3)))//2,(int(m.group(2))+int(m.group(4)))//2))
    return out
def texts(root): return [t for t,d,x,y in nodes(root) if t]
def tap(x,y,w=1.0): adb("shell","input","tap",str(x),str(y)); time.sleep(w)
def dismiss():
    for _ in range(3):
        root=dump(); ts=texts(root)
        hit=[(x,y) for t,d,x,y in nodes(root) if "GOT IT" in t]
        if hit: tap(hit[0][0],hit[0][1],1.5); continue
        break
def launch(title,tmdb,tv=False,sheet=None):
    adb("shell","am","force-stop","com.spytube.app"); time.sleep(1)
    cmd="am start -n com.spytube.app/.PlayerActivity --es title "+shlex.quote(title)+" --es tmdbId "+str(tmdb)
    if tv: cmd+=" --ez isTv true --ei season 1 --ei episode 1"
    if sheet: cmd+=" --es initialSheet "+sheet
    print(adb("shell",cmd),flush=True); time.sleep(3); dismiss()
def times(ts):
    return [t for t in ts if re.fullmatch(r"-?\d+:\d{2}(:\d{2})?",t.strip())]
def wait_advance(name,seconds=50):
    shot(name+"-a"); t0=texts(dump()); print(name,"t0",times(t0),t0[:15],flush=True)
    err=False
    for i in range(seconds//10):
        time.sleep(10); dismiss(); ts=texts(dump()); print(name,"poll",times(ts),ts[:12],flush=True)
        if any(k in " ".join(ts).lower() for k in ["couldn't play","no sources","playback failed","source could not"]): err=True; break
    shot(name+"-b"); t1=texts(dump()); print(name,"t1",times(t1),flush=True)
    return {"times_a":times(t0),"times_b":times(t1),"error_text":err}
def find_provider(root,prov):
    # prefer Hindi row: chip node whose row (y +-60) has Hindi text
    ns=nodes(root); cands=[(x,y) for t,d,x,y in ns if t.strip().lower()==prov.lower()]
    for x,y in cands:
        if any("hindi" in t.lower() and abs(yy-y)<70 for t,d,xx,yy in ns): return (x,y,True)
    if cands: return (cands[0][0],cands[0][1],False)
    return None
def test_provider(title,tmdb,tv,prov):
    name=re.sub(r"[^a-z0-9]+","-",title.lower())+"-"+prov.lower()
    launch(title,tmdb,tv,sheet="quality"); time.sleep(30); dismiss()
    found=None; alltexts=[]
    for i in range(8):
        root=dump(); alltexts=texts(root); print(name,"sheet",alltexts,flush=True)
        found=find_provider(root,prov)
        if found: break
        adb("shell","input","swipe","1200","800","1200","320","300"); time.sleep(1)
    if not found:
        shot(name+"-absent"); RESULTS.append({"title":title,"provider":prov,"result":"absent","sheet_texts":alltexts}); return
    x,y,hindi=found; print(name,"tap",x,y,"hindi_row",hindi,flush=True); tap(x,y,2)
    r=wait_advance(name,50)
    r.update({"title":title,"provider":prov,"hindi_row":hindi,"result":"tapped"})
    RESULTS.append(r)
def main():
    print(adb("root"),flush=True); time.sleep(2)
    print(adb("install","-r","app-release.apk",timeout=180),flush=True)
    adb("logcat","-c")
    for p in ["android.permission.POST_NOTIFICATIONS","android.permission.BLUETOOTH_CONNECT","android.permission.NEARBY_WIFI_DEVICES"]:
        adb("shell","pm","grant","com.spytube.app",p)
    launch("Deadpool & Wolverine",533535); r=wait_advance("deadpool-auto",45); RESULTS.append({"title":"Deadpool & Wolverine","provider":"Auto","result":"tapped",**r})
    launch("Deadpool & Wolverine",533535,sheet="quality"); time.sleep(30); dismiss(); shot("deadpool-quality"); print("quality",texts(dump()),flush=True)
    for prov in ["MovieBox","NxSha","4KHDHub","HDHub4U","Stremio","Torrent"]:
        test_provider("Deadpool & Wolverine",533535,False,prov)
    test_provider("Squid Game",93405,True,"Dramachi")
    test_provider("Squid Game",93405,True,"Stremio")
    launch("Deadpool & Wolverine",533535,sheet="audio"); time.sleep(30); dismiss(); shot("deadpool-audio"); print("audio",texts(dump()),flush=True)
    with open(os.path.join(OUT,"results.json"),"w") as f: json.dump(RESULTS,f,indent=1)
    with open(os.path.join(OUT,"logcat.txt"),"w") as f: f.write(adb("logcat","-d",timeout=120))
    print("RESULTS",json.dumps(RESULTS),flush=True); print("done",flush=True)
if __name__=="__main__": main()
