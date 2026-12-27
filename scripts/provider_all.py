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
    h=hashlib.md5(open(p,'rb').read()).hexdigest()[:10] if os.path.exists(p) else ""
    print("shot",n,h,flush=True); return h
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
        root=dump(); hit=[(x,y) for t,d,x,y in nodes(root) if "GOT IT" in t]
        if hit: tap(hit[0][0],hit[0][1],1.5); continue
        break
def launch(title,tmdb,tv=False,sheet=None):
    adb("shell","am","force-stop","com.spytube.app"); time.sleep(1); adb("logcat","-c")
    cmd="am start -n com.spytube.app/.PlayerActivity --es title "+shlex.quote(title)+" --es tmdbId "+str(tmdb)
    if tv: cmd+=" --ez isTv true --ei season 1 --ei episode 1"
    if sheet: cmd+=" --es initialSheet "+sheet
    print(adb("shell",cmd),flush=True); time.sleep(3); dismiss()
def rows(root):
    ns=nodes(root); out=[]
    chips=[(t,x,y) for t,d,x,y in ns if t in ("MovieBox","NxSha","4KHDHub","HDHub4U","Stremio","Torrent","Dramachi")]
    for chip,x,y in chips:
        sub=""; qual=""
        for t,d,xx,yy in ns:
            if not t or t==chip: continue
            if abs(yy-y)<45 and xx<x: sub=t
            if 30 < (y-yy) < 110 and xx<1500: qual=t
        out.append({"chip":chip,"quality":qual,"subtitle":sub,"x":x,"y":y})
    return out
def scroll_down(): adb("shell","input","swipe","1200","780","1200","330","300"); time.sleep(1.2)
def scroll_up(): adb("shell","input","swipe","1200","330","1200","780","300"); time.sleep(1.2)
def find_row(pred,passes=2):
    seen=[]; keys=set()
    for p in range(passes):
        stale=0
        for i in range(70):
            root=dump(); rs=rows(root); before=len(seen)
            for r in rs:
                key=(r["chip"],r["quality"],r["subtitle"])
                if key not in keys: keys.add(key); seen.append(r)
                if pred(r): return r,seen
            stale=stale+1 if len(seen)==before else 0
            if stale>=5: break
            scroll_down()
        if p+1<passes:
            for i in range(40): scroll_up()
            time.sleep(15)
    return None,seen
def parse_times(ts):
    vals=[]
    for t in ts:
        m=re.fullmatch(r"-?(\d+):(\d{2})(?::(\d{2}))?",t.strip())
        if m:
            v=int(m.group(1))*60+int(m.group(2))
            if m.group(3): v=int(m.group(1))*3600+int(m.group(2))*60+int(m.group(3))
            vals.append((t,-v if t.startswith("-") else v))
    return vals
def sanitize(txt):
    txt=re.sub(r'https?://([^/\s,)]+)\S*',r'<\1>',txt)
    txt=re.sub(r'magnet:\?\S+','<magnet>',txt)
    return txt
def save_log(name):
    txt=sanitize(adb("logcat","-d",timeout=120))
    with open(os.path.join(OUT,name+"-log.txt"),"w") as f: f.write(txt)
    keys=[]
    for line in txt.splitlines():
        if re.search(r'Playback error: code|Stall watchdog|Same-row|Fresh re-resolve|Dramachi sources|landing resolver|Scraper .*returned|Video size active|MovieBox h5 sources|Trying next|Unable|extractionFailed',line):
            keys.append(line[18:][:320])
    return keys[-40:]
def wait_advance(name,seconds):
    ha=shot(name+"-a"); t0=texts(dump())
    err=""
    steps=max(1,seconds//10)
    for i in range(steps):
        time.sleep(10); dismiss(); ts=texts(dump())
        print(name,"poll",parse_times(ts),ts[:10],flush=True)
        low=" ".join(ts).lower()
        if "unable to load" in low: err="Unable to load video"
    tap(1200,540,1.5); ts1=texts(dump()); hb=shot(name+"-b")
    time.sleep(12); tap(1200,540,1.0); ts2=texts(dump()); hc=shot(name+"-controls")
    p1=[v for t,v in parse_times(ts1) if v>=0]; p2=[v for t,v in parse_times(ts2) if v>=0]
    # position is the smallest non-negative time that grows; duration is max
    pos1=min(p1) if p1 else None; pos2=min(p2) if p2 else None
    advancing=bool(pos1 is not None and pos2 is not None and pos2>pos1+3)
    return {"shot_a":ha,"shot_b":hb,"shot_controls":hc,"frame_changed":ha!=hb,
            "times_1":parse_times(ts1),"times_2":parse_times(ts2),
            "pos_1":pos1,"pos_2":pos2,"advancing":advancing,"error_text":err,
            "texts":ts2[:20]}
def test(name,title,tmdb,tv,pred,wait_s=70):
    launch(title,tmdb,tv,sheet="quality"); time.sleep(38); dismiss()
    shot(name+"-sheet")
    row,seen=find_row(pred)
    counts={}
    for r in seen: counts[r["chip"]]=counts.get(r["chip"],0)+1
    print(name,"seen counts",counts,"seen",seen[:30],flush=True)
    if not row:
        shot(name+"-absent")
        RESULTS.append({"test":name,"title":title,"result":"absent","counts":counts,"seen":seen,"log":save_log(name)})
        return
    print(name,"tap row",row,flush=True); tap(row["x"],row["y"],3)
    r=wait_advance(name,wait_s)
    r.update({"test":name,"title":title,"result":"tapped","row":row,"counts":counts,"log":save_log(name)})
    RESULTS.append(r)
    print(name,"RESULT",json.dumps({k:r[k] for k in ("result","row","advancing","pos_1","pos_2","error_text")}),flush=True)
def main():
    print(adb("root"),flush=True); time.sleep(2)
    print(adb("install","-r","app-release.apk",timeout=180),flush=True)
    for p in ["android.permission.POST_NOTIFICATIONS","android.permission.BLUETOOTH_CONNECT","android.permission.NEARBY_WIFI_DEVICES"]:
        adb("shell","pm","grant","com.spytube.app",p)
    # Dramachi origin row: chip reads MovieBox, Hindi 540p subtitle.
    test("squid-dramachi-hindi-540","Squid Game",93405,True,
         lambda r: r["quality"].startswith("540") and "hindi" in r["subtitle"].lower(),70)
    test("deadpool-moviebox-hindi-480","Deadpool & Wolverine",533535,False,
         lambda r: r["chip"]=="MovieBox" and r["quality"].startswith("480") and "hindi" in r["subtitle"].lower(),70)
    test("deadpool-hdhub4u-hindi","Deadpool & Wolverine",533535,False,
         lambda r: r["chip"]=="HDHub4U" and "hindi" in r["subtitle"].lower(),80)
    test("deadpool-torrent-2160","Deadpool & Wolverine",533535,False,
         lambda r: r["chip"]=="Torrent" and "2160" in r["quality"],110)
    with open(os.path.join(OUT,"results.json"),"w") as f: json.dump(RESULTS,f,indent=1)
    print("RESULTS",json.dumps(RESULTS)[:4000],flush=True); print("done",flush=True)
if __name__=="__main__": main()
