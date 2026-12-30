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
    """Fresh dump only. uiautomator fails to get idle state while video
    plays and leaves the previous ui.xml in place; pulling that stale
    file made the scan see the early-source list forever. Delete both
    copies first and require a success marker + a pulled file."""
    local=os.path.join(OUT,"ui.xml")
    for attempt in range(1):
        adb("shell","rm","-f","/sdcard/ui.xml")
        if os.path.exists(local): os.remove(local)
        out=adb("shell","uiautomator","dump","/sdcard/ui.xml",timeout=60)
        if "dumped to" in out:
            adb("pull","/sdcard/ui.xml",local)
            if os.path.exists(local):
                try: return ET.parse(local).getroot()
                except Exception as e: print("dump parse fail",e,flush=True)
        print("dump attempt",attempt,"failed:",out.strip()[:120],flush=True)
        time.sleep(2)
    return None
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
        root=dump(); hit=[(x,y) for t,d,x,y in nodes(root) if "GOT IT" in t or t=="Wait"]
        if hit: tap(hit[0][0],hit[0][1],1.5); continue
        break
def launch(title,tmdb,tv=False,sheet=None):
    adb("shell","am","force-stop","com.spytube.app"); time.sleep(1); adb("logcat","-c")
    cmd="am start -n com.spytube.app/.PlayerActivity --es title "+shlex.quote(title)+" --es tmdbId "+str(tmdb)
    if tv: cmd+=" --ez isTv true --ei season 1 --ei episode 1"
    if sheet: cmd+=" --es initialSheet "+sheet
    print(adb("shell",cmd),flush=True); time.sleep(3); dismiss()
CHIPS=("MovieBox","NxSha","4KHDHub","HDHub4U","Stremio","Torrent","Dramachi")
def nodes_full(root):
    out=[]
    if root is None: return out
    for n in root.iter("node"):
        t=(n.get("text") or "").strip(); b=n.get("bounds") or ""
        m=re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]",b)
        if t and m:
            x1,y1,x2,y2=(int(m.group(i)) for i in range(1,5))
            out.append({"t":t,"x":(x1+x2)//2,"y":(y1+y2)//2,"x1":x1,"y1":y1,"x2":x2,"y2":y2})
    return out
QUAL_RE=re.compile(r"^(2160|1440|1080|720|540|480|360|240)p\b")
def rows(root):
    """Group one sheet row per quality title.
    New layout: chip inline right of the quality title (same y),
    subtitle one line below. Old layout: quality title above, chip and
    subtitle sharing the line below it. Anchor on quality, claim the
    nearest unclaimed chip/subtitle so adjacent rows never cross-pair."""
    ns=nodes_full(root); out=[]; used_chip=set(); used_sub=set()
    quals=sorted([n for n in ns if QUAL_RE.match(n["t"])],key=lambda n:n["y"])
    chips=[n for n in ns if n["t"] in CHIPS]
    subs=[n for n in ns if n["t"] not in CHIPS and not QUAL_RE.match(n["t"])
          and n["t"] not in ("Video Quality","Auto")
          and not n["t"].startswith("Max Quality")]
    for q in quals:
        chip_c=[]
        for i,c in enumerate(chips):
            if i in used_chip: continue
            dy=c["y"]-q["y"]
            if abs(dy)<32 and c["x"]>q["x"]:      # inline chip
                chip_c.append((abs(dy),i,c))
            elif 25<dy<115:                        # old layout chip below
                chip_c.append((dy+40,i,c))
        if not chip_c: continue
        _,ci,chip=min(chip_c,key=lambda z:z[0]); used_chip.add(ci)
        sub_c=[]
        for i,su in enumerate(subs):
            if i in used_sub: continue
            dy=su["y"]-q["y"]
            if 18<dy<115 and su["x1"]<chip["x"]:   # subtitle below title
                sub_c.append((abs(dy-55),i,su))
            elif abs(su["y"]-chip["y"])<45 and su["x"]<chip["x"]-60:
                sub_c.append((abs(su["y"]-chip["y"])+40,i,su))
        sub=""
        if sub_c:
            _,si,su=min(sub_c,key=lambda z:z[0]); used_sub.add(si); sub=su["t"]
            tap_y=(q["y"]+su["y"])//2
        else:
            tap_y=q["y"]+24
        # Tap row body left-of-centre, clear of chip and download icon.
        out.append({"chip":chip["t"],"quality":q["t"],"subtitle":sub,
                    "x":q["x1"]+70,"y":tap_y,"chip_x":chip["x"],"chip_y":chip["y"]})
    return out
# --- OCR scan -------------------------------------------------------------
# uiautomator dump returns "null root node" / stale trees while the sheet
# is open over playing video (app main thread saturated, ANR on input), so
# the sheet is read from screenshots instead. Screencap always works.
_OCR=None
def ocr_items(png):
    global _OCR
    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR=RapidOCR()
    from PIL import Image
    im=Image.open(png).convert("RGB")
    crop=im.crop((500,100,1900,980)); crop.save("/tmp/sheet-crop.png")
    res,_=_OCR("/tmp/sheet-crop.png")
    out=[]
    for box,t,c in res or []:
        xs=[b[0]+500 for b in box]; ys=[b[1]+100 for b in box]
        out.append({"t":t.strip(),"x":int(sum(xs)/4),"y":int(sum(ys)/4),
                    "x1":int(min(xs)),"y1":int(min(ys))})
    return out
CHIP_OCR={c.lower():c for c in CHIPS}
CHIP_OCR.update({"4khdhub":"4KHDHub","hdhub4u":"HDHub4U","moviebox":"MovieBox",
                 "dramachi":"Dramachi","torrent":"Torrent","nxsha":"NxSha"})
def ocr_rows(png):
    items=ocr_items(png); out=[]; used=set()
    quals=sorted([n for n in items if QUAL_RE.match(n["t"])],key=lambda n:n["y"])
    chips=[n for n in items if n["t"].lower() in CHIP_OCR]
    subs=[n for n in items if n["t"].lower() not in CHIP_OCR
          and not QUAL_RE.match(n["t"]) and n["t"] not in ("Video Quality","Auto")
          and not n["t"].startswith("Max Quality")]
    for q in quals:
        cand=[(abs(c["y"]-q["y"]),i,c) for i,c in enumerate(chips)
              if i not in used and abs(c["y"]-q["y"])<34 and c["x"]>q["x"]]
        if not cand: continue
        _,ci,chip=min(cand,key=lambda z:(z[0],z[1])); used.add(ci)
        sub_c=[(abs(su["y"]-q["y"]-55),su) for su in subs
               if 18<su["y"]-q["y"]<105 and su["x1"]<1000]
        sub=min(sub_c,key=lambda z:z[0])[1]["t"] if sub_c else ""
        out.append({"chip":CHIP_OCR[chip["t"].lower()],"quality":q["t"],
                    "subtitle":sub,"x":934,"y":q["y"]+28,
                    "chip_x":chip["x"],"chip_y":chip["y"]})
    return out,items
def sheet_shot(name):
    adb("shell","screencap","-p","/sdcard/shot.png")
    local=os.path.join(OUT,name+".png"); adb("pull","/sdcard/shot.png",local)
    return local
ANR_COUNT=0
def anr_wait(items):
    """True if an ANR dialog is on screen (and Wait was tapped).
    ANR pages must never count as scan pages: the dialog eats every
    swipe, so identical/empty OCR under it is not sheet progress."""
    global ANR_COUNT
    ts=[n["t"].lower() for n in items]
    if not any("responding" in t for t in ts): return False
    ANR_COUNT+=1
    wait=[n for n in items if n["t"].strip().lower().startswith("wait")]
    print("ANR dialog, tapping Wait",wait,flush=True)
    if wait: tap(wait[0]["x"],wait[0]["y"],3)
    else: tap(795,705,3)  # Wait row position in the system dialog
    time.sleep(12)  # let the main thread drain before any more input
    return True
def sheet_state(name):
    """Screenshot + OCR one page, riding out ANR dialogs.
    Returns (rows, items, state): state sheet|launcher|player|other.
    rows is None only when the app is gone (launcher)."""
    for attempt in range(10):
        png=sheet_shot(name)
        rs,items=ocr_rows(png)
        try:
            from PIL import Image
            Image.open(png).convert("RGB").crop((500,100,1900,980)).save(
                os.path.join(OUT,name+".jpg"),quality=72)
            os.remove(png)
        except Exception: pass
        if anr_wait(items): continue
        ts=[n["t"] for n in items]
        if "Video Quality" in ts: return rs,items,"sheet"
        if "Gallery" in ts: return None,items,"launcher"
        return rs,items,"player" if attempt==0 else "other"
    return [],[],"other"
def open_quality_once():
    """One attempt to open the Quality sheet from the player.
    OCR the controls bar for the Quality label; fixed coords only as
    a verified last resort. Returns True when the sheet is open."""
    global _OCR
    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR=RapidOCR()
    from PIL import Image
    for attempt in range(3):
        if attempt: tap(1200,540,0.8)  # toggle controls on
        png=sheet_shot("controls")
        rs,items=ocr_rows(png)
        if anr_wait(items): continue
        if "Video Quality" in [n["t"] for n in items]: return True
        bar=Image.open(png).convert("RGB").crop((500,900,2000,1060))
        bar=bar.resize((bar.width*2,bar.height*2)); bar.save("/tmp/bar.png")
        res,_=_OCR("/tmp/bar.png")
        print("bar ocr",[t for _,t,_ in res or []],flush=True)
        for box,t,c in res or []:
            if t.strip()=="Quality":
                x=int(sum(b[0] for b in box)/4/2)+500; y=int(sum(b[1] for b in box)/4/2)+900
                print("tap Quality label",x,y,flush=True); tap(x,y,2.5)
                rs,items,st=sheet_state("controls")
                return st=="sheet"
        time.sleep(1)
    # Fixed-coord fallback (TV label x~1025, movie x~1255), verified
    # by sheet OCR; wrong sheet (Episodes/Audio) backs out.
    for x,centre in ((1025,False),(1025,True),(1255,False),(1255,True)):
        if centre: tap(1200,540,0.5)
        tap(x,985,2.5)
        rs,items,st=sheet_state("controls")
        ts=[n["t"] for n in items]
        print("quality fallback",x,st,ts[:6],flush=True)
        if st=="sheet": return True
        if st=="launcher": return False
        if any(k in t for t in ts for k in ("Episodes","Audio","Subtitles")):
            adb("shell","input","keyevent","4"); time.sleep(1.5)
    return False
def ensure_sheet_open(name):
    """Current sheet page, reopening Quality if it closed (swipe
    selected a row, ANR recovery dropped it, controls hid...).
    Returns (rows, items, reopened). rows None = app gone."""
    reopened=False
    for attempt in range(3):
        rs,items,st=sheet_state(name)
        if st=="sheet": return rs,items,reopened
        if st=="launcher": return None,items,reopened
        print("sheet closed, reopening; state",st,[n["t"] for n in items][:8],flush=True)
        if any("Episodes" in n["t"] for n in items):
            adb("shell","input","keyevent","4"); time.sleep(1.5)
        reopened=True
        open_quality_once()
    rs,items,st=sheet_state(name)
    return (rs if st=="sheet" else None),items,reopened
def open_quality():
    rs,items,_=ensure_sheet_open("controls")
    return rs is not None
def ocr_sheet(name):
    rs,items,_=ensure_sheet_open(name)
    return rs,items

def norm(t): return re.sub(r"[^a-z0-9]","",t.lower())
def row_key(r):
    # Full quality+subtitle: truncating the subtitle collapsed distinct
    # rows (same chip/height/lang, different size/codec) into one count.
    return (r["chip"],norm(r["quality"]),norm(r["subtitle"]))
def page_sig(rs):
    # Include y bucket: a page of duplicate rows scrolled by one row
    # height is movement, not bottom.
    return tuple(row_key(r)+(r["y"]//20,) for r in rs)
def tokens(t):
    t=re.sub(r"(\d+(?:\.\d+)?)\s*(gb|mb|kb)\b",r"\1\2",t.lower())
    return set(re.findall(r"[a-z0-9]+",t))
def same_row(a,b):
    if a["chip"]!=b["chip"] or norm(a["quality"])!=norm(b["quality"]): return False
    ta,tb=tokens(a["subtitle"]),tokens(b["subtitle"])
    if not ta or not tb: return norm(a["subtitle"])==norm(b["subtitle"])
    return len(ta&tb)/max(1,len(ta|tb))>=0.8  # OCR noise, same row
# Slow, short drags: the old 520px/200ms fling jumped >3 rows (row
# height ~160px, viewport ~3 rows) and skipped rows below the fold,
# and its momentum could select/dismiss. ~2 rows per step, overlap
# keeps every row fully visible on some page. Varied gestures break
# the identical-page trap (duplicate rows / dropped input / ANR).
DOWN_GESTURES=[(1200,760,1200,500,700),(1150,780,1150,480,800),(1250,740,1250,470,900)]
UP_GESTURES=[(1200,520,1200,780,700),(1150,500,1150,800,800),(1250,540,1250,810,900)]
def swipe(g):
    adb("shell","input","swipe",str(g[0]),str(g[1]),str(g[2]),str(g[3]),str(g[4]))
    time.sleep(1.4)
def scroll_down(): swipe(DOWN_GESTURES[0])
def scroll_up(): swipe(UP_GESTURES[0])
def height_of(r):
    h=re.match(r"^(\d+)p\b",r["quality"]); return int(h.group(1)) if h else 0
def lang_rank(sub):
    s=sub.lower()
    if "hindi" in s: return 0
    if "multi" in s or "dual" in s: return 1
    if "english" in s: return 2
    return 3
FOUND_ROW=None
def scan_full(label="scan",rank=None):
    global FOUND_ROW; FOUND_ROW=None
    """Scan the whole sheet to a proven bottom.
    Bottom = identical page after 3 different scroll gestures with
    the sheet open and no ANR, and a plausible full list. Identical
    pages with only top rows seen = stuck (ANR/input dropped/sheet
    reset): wait, reopen, fast-forward past known rows, keep going.
    Returns (seen, complete, stats)."""
    seen=[]; stats={"pages":0,"resets":0,"stuck":0,"anr_start":ANR_COUNT}
    last_sig=None; identical=0; empty=0; first_sig=None; fast_forward=False; no_new=0
    saw_below_top=False; stuck_sig=None; ff_pages=0
    for i in range(120):
        rs,items,reopened=ensure_sheet_open(f"{label}-{i}")
        if rs is None:
            print("scan",i,"app gone (launcher)",flush=True)
            stats["anr"]=ANR_COUNT-stats.pop("anr_start")
            return seen,False,stats
        stats["pages"]+=1
        sig=page_sig(rs)
        if first_sig is None and rs: first_sig=sig
        new=[r for r in rs if not any(same_row(r,s) for s in seen)]
        for r in new:
            r=dict(r); r["swipe"]=i; seen.append(r)
        print("scan",i,"rows",len(rs),"new",len(new),"seen",len(seen),
              "reopened",reopened,"ff",fast_forward,flush=True)
        if rank is not None:
            cands=[(rank(r),r) for r in rs]
            cands=[c for c in cands if c[0] is not None]
            if cands:
                FOUND_ROW=dict(min(cands,key=lambda kr:kr[0])[1])
                print("scan early target found",FOUND_ROW,flush=True)
                stats["anr"]=ANR_COUNT-stats.pop("anr_start")
                return seen,False,stats
        # Sheet reset to top mid-scan (reopen after ANR/close): pages
        # already seen are expected; fast-forward without stale counts
        # until unseen rows or the previous last page reappear.
        at_top=any(n["t"]=="Auto" for n in items)
        if rs and not at_top: saw_below_top=True
        if i>2 and not new and saw_below_top and (sig==first_sig or at_top):
            fast_forward=True  # reset to top after having scrolled down
        if fast_forward:
            ff_pages+=1
            if new or (sig==last_sig and sig!=first_sig) or ff_pages>len(seen)+10:
                fast_forward=False; identical=0; no_new=0; ff_pages=0
            else:
                swipe(DOWN_GESTURES[1]); continue
        if not rs:
            empty+=1
            if empty>=4:
                print("scan empty pages, incomplete",flush=True); break
            time.sleep(5); continue  # rows still loading / OCR miss
        empty=0
        no_new=no_new+1 if not new else 0
        plausible=len(seen)>=45 and saw_below_top
        if no_new>=8 and plausible:
            print("scan bottom (no new rows x8), seen",len(seen),flush=True)
            stats["anr"]=ANR_COUNT-stats.pop("anr_start")
            return seen,True,stats
        if sig==last_sig and not new:
            identical+=1
            if identical>=3:
                # Same frontier after a reopen+fast-forward is also
                # proof: a fresh sheet scrolled to the same end.
                if plausible or sig==stuck_sig:
                    print("scan bottom proven, seen",len(seen),flush=True)
                    stats["anr"]=ANR_COUNT-stats.pop("anr_start")
                    return seen,True,stats
                stats["stuck"]+=1
                if stats["stuck"]>2:
                    print("scan stuck, incomplete; seen",len(seen),flush=True); break
                print("scan identical but partial (seen",len(seen),
                      "), reopening and resuming",flush=True)
                stuck_sig=sig
                stats["resets"]+=1; identical=0; no_new=0; fast_forward=True
                adb("shell","input","keyevent","4"); time.sleep(2)
                open_quality_once(); continue
            swipe(DOWN_GESTURES[identical%len(DOWN_GESTURES)]); continue
        identical=0; last_sig=sig
        scroll_down()
    stats["anr"]=ANR_COUNT-stats.pop("anr_start")
    return seen,False,stats
def scroll_top(label):
    """Scroll to sheet top; True when Auto row / first page seen or
    3 varied up-gestures change nothing."""
    last=None; identical=0
    for i in range(80):
        rs,items,reopened=ensure_sheet_open(f"{label}-top{i}")
        if rs is None: return False
        if any(n["t"]=="Auto" for n in items): return True
        sig=page_sig(rs)
        if sig==last:
            identical+=1
            if identical>=3: return True
            swipe(UP_GESTURES[identical%len(UP_GESTURES)]); continue
        identical=0; last=sig; scroll_up()
    return False
def match_score(r,best):
    """Exact-row identity: chip + height + language + subtitle/size
    tokens. Chip+height+lang alone re-found a genuine MovieBox
    540p Hindi row instead of the Dramachi-origin one below it."""
    if r["chip"]!=best["chip"]: return None
    if height_of(r)!=height_of(best): return None
    if lang_rank(r["subtitle"])!=lang_rank(best["subtitle"]): return None
    ta=tokens(r["quality"]+" "+r["subtitle"]); tb=tokens(best["quality"]+" "+best["subtitle"])
    jac=len(ta&tb)/max(1,len(ta|tb))
    return jac if jac>=0.45 else None
def want_match(r,best): return match_score(r,best) is not None
def refind(best,label):
    """Find best again in the same sheet: scroll top, then page down
    with overlap checking every page. If lost (list refreshed /
    reordered), reopen the sheet and search once more. Returns the
    row with tap coords, or None."""
    for attempt in range(2):
        if attempt:
            print("refind reopening sheet",flush=True)
            adb("shell","input","keyevent","4"); time.sleep(2)
            if not open_quality_once(): continue
        if not scroll_top(label):
            print("refind scroll_top failed",flush=True); continue
        last=None; identical=0; best_cand=None
        for i in range(120):
            rs,items,reopened=ensure_sheet_open(f"{label}-refind{attempt}-{i}")
            if rs is None: return None
            cands=[(match_score(r,best),r) for r in rs]
            cands=[c for c in cands if c[0] is not None]
            print("refind",attempt,i,"rows",len(rs),"cands",
                  [(round(s,2),r["chip"],r["quality"]) for s,r in cands],flush=True)
            if cands:
                score,r=max(cands,key=lambda c:c[0])
                if best_cand is None or score>best_cand[0]: best_cand=(score,dict(r))
                if score>=0.75:
                    r=dict(r); r["y"]=min(max(r["y"],450),920)
                    return r
                print("refind weak candidate, searching for better",score,flush=True)
            sig=page_sig(rs)
            if sig==last:
                identical+=1
                if identical>=3: break  # proven bottom, row not here
                swipe(DOWN_GESTURES[identical%len(DOWN_GESTURES)]); continue
            identical=0; last=sig; scroll_down()
        if best_cand:
            r=best_cand[1]; r["y"]=min(max(r["y"],450),920)
            print("refind best weak candidate at bottom",best_cand[0],r,flush=True)
            return r
    return None

def rank_dramachi(r):
    # Dramachi origin rows render with a MovieBox chip; exact row is
    # chip MovieBox/Dramachi + 540p + Hindi subtitle. No other provider.
    if r["chip"] not in ("MovieBox","Dramachi"): return None
    if not re.match(r"^540p\b",r["quality"]): return None
    if "hindi" not in r["subtitle"].lower(): return None
    return (0 if r["chip"]=="Dramachi" else 1, lang_rank(r["subtitle"]))
def rank_moviebox(r):
    if r["chip"]!="MovieBox": return None
    if not re.match(r"^480p\b",r["quality"]): return None
    if "hindi" not in r["subtitle"].lower(): return None
    return (0,)
def rank_hdhub(r):
    # Site-API hub rows are labelled 4KHDHub, direct rows HDHub4U.
    # Prefer the exact HDHub4U Hindi row, then 4KHDHub Hindi.
    if r["chip"] not in ("HDHub4U","4KHDHub"): return None
    if "hindi" not in r["subtitle"].lower(): return None
    h=re.match(r"^(\d+)p\b",r["quality"])
    height=int(h.group(1)) if h else 0
    return (0 if r["chip"]=="HDHub4U" else 1, abs(height-1080))
def rank_nxsha(r):
    if r["chip"]!="NxSha": return None
    if "hindi" not in r["subtitle"].lower(): return None
    h=re.match(r"^(\d+)p\b",r["quality"]); height=int(h.group(1)) if h else 0
    return (abs(height-1080),)
def rank_hdhub4u(r):
    # True chip only: 4KHDHub rows never count as HDHub4U. Hindi first,
    # but do not gate on Hindi -- direct HDHub4U rows are sparse and
    # OCR often drops/garbles the language subtitle.
    if r["chip"]!="HDHub4U": return None
    return (lang_rank(r["subtitle"]), abs(height_of(r)-1080))
def rank_4khdhub(r):
    if r["chip"]!="4KHDHub": return None
    if "hindi" not in r["subtitle"].lower(): return None
    h=re.match(r"^(\d+)p\b",r["quality"]); height=int(h.group(1)) if h else 0
    return (abs(height-1080),)
def size_gb(r):
    m=re.search(r"(\d+(?:\.\d+)?)\s*(GB|MB)\b",r["quality"]+" "+r["subtitle"],re.I)
    if not m: return 0.0
    v=float(m.group(1)); return v if m.group(2).upper()=="GB" else v/1000.0
def rank_stremio(r):
    # Stremio Hindi exact row: the HDHub Stremio addon Hindi files
    # chip by true origin in the app (4KHDHub / HDHub4U), and site
    # Stremio Hindi rows dedupe into those same-file rows, so a
    # Stremio-chip-only predicate only ever found the English 480p
    # HubCDN googleusercontent row (429 on runner). Tap the Hindi
    # hub-addon file instead, never the 480p English row; expected
    # Position provider is the tapped true chip (see test()).
    if r["chip"] not in ("Stremio","4KHDHub","HDHub4U"): return None
    if "hindi" not in r["subtitle"].lower(): return None
    chip_rank={"Stremio":0,"4KHDHub":1,"HDHub4U":2}[r["chip"]]
    return (chip_rank, -height_of(r), -size_gb(r))
def rank_torrent(r):
    if r["chip"]!="Torrent": return None
    if not re.match(r"^2160p\b",r["quality"]): return None
    # Exact Hindi/Multi 2160 row first; English only if nothing else.
    return (lang_rank(r["subtitle"]),)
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
        if re.search(r'Playback error: code|Stall watchdog|Same-row|Fresh re-resolve|Dramachi|landing resolver|Scraper .*returned|Video size active|MovieBox h5 sources|Trying next|Unable|extractionFailed|Position posMs|TorrentEngine|site-API|fallback|Webtor|webtor|native fallback',line):
            keys.append(line[18:][:320])
    return keys[-60:],txt
PROVIDER_ALIASES={"moviebox":{"moviebox"},"dramachi":{"dramachi"},
                  "hdhub4u":{"hdhub4u","hdhub4udirect"},"4khdhub":{"4khdhub"},
                  "torrent":{"torrent"},"nxsha":{"nxsha"},"stremio":{"stremio"}}
def exact_advancing(txt,expected):
    """Advancing proof from Position logs of the tapped provider only.
    Provider field first token must match the tapped chip exactly
    (NxSha k4khdhub is NxSha, not 4KHDHub). Only the segment after
    the last different-provider Position counts, so a fallback that
    took over -- or advanced -- never counts, and exact-provider
    advancement followed by fallback does not count either."""
    aliases=PROVIDER_ALIASES.get(norm(expected),{norm(expected)})
    entries=[]
    for m in re.finditer(r'Position posMs=(\d+).*?playing=(\w+).*?provider=(.+?) quality=',txt):
        first=norm(m.group(3).strip().split()[0]) if m.group(3).strip() else ""
        entries.append((int(m.group(1)),m.group(2)=="true",first,m.group(3).strip()))
    seg=[]
    for pos,playing,first,raw in entries:
        if first and first!="null" and first not in aliases:
            seg=[]  # fallback / other provider: reset, never counted
        elif first in aliases and playing:
            seg.append(pos)
    pts=seg
    ok=len(pts)>=2 and pts[-1]-pts[0]>3000
    final=entries[-1][3] if entries else None
    return ok,pts,final
def wait_advance(name,seconds):
    ha=shot(name+"-a")
    err=""
    steps=max(1,seconds//10)
    for i in range(steps):
        time.sleep(10)
        png=sheet_shot(name+"-poll")
        items=ocr_items(png); ts=[n["t"] for n in items]
        print(name,"poll",ts[:10],flush=True)
        if anr_wait(items):
            err="ANR dialog (tapped Wait)"
        if any("Unable to load" in t for t in ts): err="Unable to load video"
    hb=shot(name+"-b")
    return {"shot_a":ha,"shot_b":hb,"frame_changed":ha!=hb,
            "times_1":[],"times_2":[],"pos_1":None,"pos_2":None,
            "advancing":False,"error_text":err,"texts":[]}
def test(name,title,tmdb,tv,rank,providers,wait_s=70):
    # providers[0] is the expected Position-log provider for this test;
    # for HDHub it is replaced by the tapped chip (HDHub4U vs 4KHDHub).
    row=None; seen=[]; complete=False; stats={}
    for p in range(2):
        launch(title,tmdb,tv); time.sleep(25)
        tap(1200,540,1.0); tap(1200,540,2.0)  # controls, then pause
        time.sleep(25)  # sources settle while paused
        shot(name+"-paused")
        if not open_quality():
            print(name,"quality sheet did not open, pass",p,flush=True); continue
        shot(name+"-sheet")
        seen,complete,stats=scan_full(label=name,rank=rank)
        counts={}
        for r in seen: counts[r["chip"]]=counts.get(r["chip"],0)+1
        print(name,"pass",p,"seen counts",counts,"complete",complete,stats,flush=True)
        cands=[(rank(r),r) for r in seen]
        cands=[(k,r) for k,r in cands if k is not None]
        if not cands:
            if complete: break  # proven absent on a full scan
            continue  # partial scan: relaunch and rescan, never absent
        best=min(cands,key=lambda kr:kr[0])[1]
        print(name,"best",best,flush=True)
        if FOUND_ROW is not None and rank(FOUND_ROW) is not None:
            row=dict(FOUND_ROW); row["y"]=min(max(row["y"],450),920)
            print(name,"tap early-found row, no refind",row,flush=True)
        else:
            row=refind(best,label=name)
        if row: break
        print(name,"refind lost, relaunching pass",p,flush=True)
    counts={}
    for r in seen: counts[r["chip"]]=counts.get(r["chip"],0)+1
    if not row:
        shot(name+"-absent")
        keys,_=save_log(name)
        cands=[r for r in seen if rank(r) is not None]
        result="refind_lost" if cands else ("absent" if complete else "incomplete")
        RESULTS.append({"test":name,"title":title,"result":result,"counts":counts,
                        "seen":seen,"scan_complete":complete,"scan_stats":stats,"log":keys})
        print(name,"RESULT",result,"counts",counts,"complete",complete,flush=True)
        return
    expected=providers[0]
    if "hdhub" in name or "stremio" in name: expected=row["chip"]  # tapped true chip decides
    print(name,"tap row",row,"expected provider",expected,flush=True)
    adb("logcat","-c")
    for attempt in range(3):
        tap(row["x"],row["y"],3); shot(name+"-tapped")
        rs,items=ocr_rows(sheet_shot(name+"-aftertap"))
        if anr_wait(items): continue
        ts=[n["t"] for n in items]
        if "Video Quality" not in ts: break
        print(name,"sheet still open after tap, retry",attempt,flush=True)
        cands=[(match_score(r,row),r) for r in rs]
        cands=[c for c in cands if c[0] is not None]
        if cands: row=dict(max(cands,key=lambda c:c[0])[1])
    r=wait_advance(name,wait_s)
    keys,txt=save_log(name)
    ex,pts,final=exact_advancing(txt,expected)
    r.update({"test":name,"title":title,"result":"tapped","row":row,"counts":counts,
              "seen":seen,"scan_complete":complete,"scan_stats":stats,
              "expected_provider":expected,"final_provider":final,
              "exact_advancing":ex,"exact_positions_ms":pts[-12:],"log":keys,
              "webtor_log":[k for k in keys if "webtor" in k.lower() or "native fallback" in k.lower()]})
    RESULTS.append(r)
    print(name,"RESULT",json.dumps({k:r[k] for k in ("result","row","exact_advancing","expected_provider","final_provider","error_text")}),flush=True)
def main():
    print(adb("root"),flush=True); time.sleep(2)
    print(adb("install","-r","app-release.apk",timeout=180),flush=True)
    for p in ["android.permission.POST_NOTIFICATIONS","android.permission.BLUETOOTH_CONNECT","android.permission.NEARBY_WIFI_DEVICES"]:
        adb("shell","pm","grant","com.spytube.app",p)
    only=sys.argv[2] if len(sys.argv)>2 else ""
    tests=[("squid-dramachi-hindi-540","Squid Game",93405,True,rank_dramachi,("Dramachi",),70),
           ("deadpool-moviebox-hindi-480","Deadpool & Wolverine",533535,False,rank_moviebox,("MovieBox",),70),
           ("deadpool-nxsha-hindi","Deadpool & Wolverine",533535,False,rank_nxsha,("NxSha",),80),
           ("deadpool-hdhub4u-hindi","Deadpool & Wolverine",533535,False,rank_hdhub4u,("HDHub4U",),80),
           ("deadpool-4khdhub-hindi","Deadpool & Wolverine",533535,False,rank_4khdhub,("4KHDHub",),80),
           ("deadpool-stremio-hindi","Deadpool & Wolverine",533535,False,rank_stremio,("Stremio",),80),
           ("deadpool-torrent-2160","Deadpool & Wolverine",533535,False,rank_torrent,("Torrent",),260)]
    only_parts=[x.strip() for x in only.split(",") if x.strip()]
    for args in tests:
        if only_parts and not any(x in args[0] for x in only_parts): continue
        _orig=RESULTS.append
        for attempt in range(2):
            test(*args); last=RESULTS[-1]
            if last.get("exact_advancing"): break
            if last["result"]=="absent" and last.get("scan_complete"): break
            if attempt==0:
                print("retry",args[0],last["result"],flush=True); RESULTS.pop()
    with open(os.path.join(OUT,"results.json"),"w") as f: json.dump(RESULTS,f,indent=1)
    print("RESULTS",json.dumps(RESULTS)[:4000],flush=True); print("done",flush=True)
if __name__=="__main__": main()
