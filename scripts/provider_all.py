#!/usr/bin/env python3
import os, re, shlex, subprocess, sys, time, xml.etree.ElementTree as ET, json, hashlib
OUT=sys.argv[1] if len(sys.argv)>1 else "results/provider-all"
os.makedirs(OUT,exist_ok=True)
RESULTS=[]
def sh(*a,timeout=90):
    r=subprocess.run(a,capture_output=True,text=True,timeout=timeout); return r.stdout+r.stderr
def adb(*a,timeout=90): return sh("adb",*a,timeout=timeout)
def shot(n):
    adb("shell","screencap","-p","/sdcard/shot.png"); adb("pull","/sdcard/shot.png",os.path.join(OUT,n+".png"))
    p=os.path.join(OUT,n+".png")
    h=hashlib.md5(open(p,"rb").read()).hexdigest()[:10] if os.path.exists(p) else "none"
    print("shot",n,h,flush=True); return h
def dump():
    adb("shell","uiautomator","dump","/sdcard/ui.xml"); adb("pull","/sdcard/ui.xml",os.path.join(OUT,"ui.xml"))
    try: return ET.parse(os.path.join(OUT,"ui.xml")).getroot()
    except Exception as e: print("dump fail",e,flush=True); return None
def nodes(root):
    out=[]
    if root is None: return out
    for n in root.iter("node"):
        t=(n.get("text") or "").strip(); d=(n.get("content-desc") or "").strip(); b=n.get("bounds") or ""
        m=re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]",b)
        if m: out.append((t,d,(int(m.group(1))+int(m.group(3)))//2,(int(m.group(2))+int(m.group(4)))//2,int(m.group(1)),int(m.group(2)),int(m.group(3)),int(m.group(4))))
    return out
def texts(root): return [t for t,*_ in nodes(root) if t]
def tap(x,y,w=1.0): adb("shell","input","tap",str(x),str(y)); time.sleep(w)
def dismiss():
    for _ in range(3):
        root=dump(); hit=[(x,y) for t,d,x,y,*_ in nodes(root) if "GOT IT" in t]
        if hit: tap(hit[0][0],hit[0][1],1.5); continue
        break
def launch(title,tmdb,tv=False,sheet=None):
    adb("shell","am","force-stop","com.spytube.app"); time.sleep(1)
    adb("logcat","-c")
    cmd="am start -n com.spytube.app/.PlayerActivity --es title "+shlex.quote(title)+" --es tmdbId "+str(tmdb)
    if tv: cmd+=" --ez isTv true --ei season 1 --ei episode 1"
    if sheet: cmd+=" --es initialSheet "+sheet
    print(adb("shell",cmd),flush=True); time.sleep(3); dismiss()
def times(ts): return [t for t in ts if re.fullmatch(r"-?\d+:\d{2}(:\d{2})?",t.strip())]
def sheet_open(root): return any("Video Quality" in t for t in texts(root))
def open_sheet():
    # tap bottom area to show controls, then tap quality label node
    for attempt in range(4):
        root=dump()
        if sheet_open(root): return True
        tap(1200,540,1.2)  # show controls (may toggle pause; resumed below if needed)
        root=dump(); ts=texts(root); print("controls",ts,flush=True)
        cand=[(x,y) for t,d,x,y,*_ in nodes(root) if re.fullmatch(r"\d{3,4}p",t) or t=="Auto"]
        if cand:
            tap(cand[-1][0],cand[-1][1],2)
            root=dump()
            if sheet_open(root): return True
        time.sleep(2)
    return sheet_open(dump())
def find_provider(root,prov):
    ns=nodes(root); cands=[(x,y) for t,d,x,y,*_ in ns if t.strip().lower()==prov.lower()]
    best=None
    for x,y in cands:
        hindi=any("hindi" in t.lower() and abs(yy-y)<90 for t,d,xx,yy,*_ in ns)
        if hindi: return (x,y,True)
        if best is None: best=(x,y,False)
    return best
def save_log(name):
    log=adb("logcat","-d",timeout=120)
    with open(os.path.join(OUT,name+"-log.txt"),"w") as f: f.write(log)
    keep=[l for l in log.splitlines() if any(k in l for k in ["PlayerActivity","ExoPlayer","MovieBox","NxSha","Dramachi","Torrent","Stremio","FourKHDHub","HDHub","Playback error","audio","Audio"])]
    print(name,"loglines",len(keep),flush=True)
    for l in keep[-25:]: print("LOG",l[:300],flush=True)
    return log
def provider_counts(log):
    # last Populated Qualities line
    lines=[l for l in log.splitlines() if "Populated Qualities" in l]
    if not lines: return {}
    last=lines[-1]
    return {p:len(re.findall(r"QualityMenuOption\(quality=[^,]+, provider="+p+r",",last)) for p in ["MovieBox","NxSha","4KHDHub","HDHub4U","Stremio","Torrent","Dramachi"]}
def wait_play(name,seconds=70):
    # poll for error text / controls time; screenshots a/b for frame change
    ha=shot(name+"-a"); t0=texts(dump())
    err=""
    for i in range(seconds//10):
        time.sleep(10); dismiss(); ts=texts(dump())
        print(name,"poll",times(ts),ts[:12],flush=True)
        low=" ".join(ts).lower()
        for k in ["unable to load","couldn't play","no sources","playback failed","this source could not play"]:
            if k in low: err=k
        if err: break
    hb=shot(name+"-b")
    # show controls for time readout: tap lower-left empty area
    tap(300,900,1.5); ts=texts(dump()); print(name,"controls-after",times(ts),ts[:15],flush=True)
    shot(name+"-controls")
    return {"shot_a":ha,"shot_b":hb,"frame_changed":ha!=hb,"times":times(ts),"error_text":err}
def test_provider(title,tmdb,tv,prov,chip=None):
    chip=chip or prov
    name=re.sub(r"[^a-z0-9]+","-",title.lower())+"-"+prov.lower()
    launch(title,tmdb,tv,sheet="quality")
    # wait sheet + sources
    found=None; seen=set()
    for i in range(30):
        time.sleep(4); dismiss(); root=dump(); ts=texts(root)
        if not sheet_open(root):
            print(name,"sheet closed, reopening",ts[:10],flush=True)
            if not open_sheet(): continue
            root=dump(); ts=texts(root)
        seen.update(ts)
        found=find_provider(root,chip)
        print(name,"scan",i,"found",found,"texts",ts[:20],flush=True)
        if found and i>=2: break
        if found and prov in ("NxSha","4KHDHub"): break
        # scroll list inside sheet: slow swipe up on rows
        adb("shell","input","swipe","1000","820","1000","420","450"); time.sleep(1.2)
    shot(name+"-sheet")
    if not found:
        log=save_log(name)
        RESULTS.append({"title":title,"provider":prov,"chip":chip,"result":"absent","counts":provider_counts(log),"seen_texts":sorted(seen)[:60]})
        return
    x,y,hindi=found
    print(name,"tap row",x,y,"hindi",hindi,flush=True)
    adb("logcat","-c")
    tap(1000,y,2)  # row body, not chip
    r=wait_play(name,70)
    log=save_log(name)
    r.update({"title":title,"provider":prov,"chip":chip,"hindi_row":hindi,"result":"tapped","counts":provider_counts(log)})
    RESULTS.append(r)
    with open(os.path.join(OUT,"results.json"),"w") as f: json.dump(RESULTS,f,indent=1)
def main():
    print(adb("root"),flush=True); time.sleep(2)
    print(adb("install","-r","app-release.apk",timeout=180),flush=True)
    for p in ["android.permission.POST_NOTIFICATIONS","android.permission.BLUETOOTH_CONNECT","android.permission.NEARBY_WIFI_DEVICES"]:
        adb("shell","pm","grant","com.spytube.app",p)
    # order: missing ones first
    test_provider("Deadpool & Wolverine",533535,False,"NxSha")
    test_provider("Deadpool & Wolverine",533535,False,"MovieBox")
    test_provider("Deadpool & Wolverine",533535,False,"HDHub4U")
    test_provider("Deadpool & Wolverine",533535,False,"Torrent")
    test_provider("Squid Game",93405,True,"Dramachi",chip="MovieBox")
    test_provider("Deadpool & Wolverine",533535,False,"Stremio")
    test_provider("Deadpool & Wolverine",533535,False,"4KHDHub")
    launch("Deadpool & Wolverine",533535,sheet="audio"); time.sleep(35); dismiss(); shot("deadpool-audio"); print("audio",texts(dump()),flush=True)
    save_log("final")
    with open(os.path.join(OUT,"results.json"),"w") as f: json.dump(RESULTS,f,indent=1)
    print("RESULTS",json.dumps(RESULTS),flush=True); print("done",flush=True)
if __name__=="__main__": main()
