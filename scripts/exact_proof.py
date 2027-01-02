#!/usr/bin/env python3
"""Exact per-provider advancing playback proof for SPYTube.

Tap one exact Quality-sheet row per provider, then require Position
log lines for that same provider, playing=true, position advancing.
Any fallback-to-next marker after the tap disqualifies the attempt:
fallback playback does not count. Also checks the Fit/Zoom/Fill
button keeps the Seek progress bar bounds fixed, and torrent cache
presence during torrent playback.
"""
import os, re, shlex, subprocess, sys, time, xml.etree.ElementTree as ET, json, hashlib
OUT = sys.argv[1] if len(sys.argv) > 1 else "results/exact-proof"
os.makedirs(OUT, exist_ok=True)
RESULTS = []
def sh(*a, timeout=90):
    r = subprocess.run(a, capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr
def adb(*a, timeout=90): return sh("adb", *a, timeout=timeout)
def shot(n):
    adb("shell", "screencap", "-p", "/sdcard/shot.png")
    adb("pull", "/sdcard/shot.png", os.path.join(OUT, n + ".png"))
    p = os.path.join(OUT, n + ".png")
    h = hashlib.md5(open(p, 'rb').read()).hexdigest()[:10] if os.path.exists(p) else ""
    print("shot", n, h, flush=True); return h
def dump(save=None):
    adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
    adb("pull", "/sdcard/ui.xml", os.path.join(OUT, "ui.xml"))
    if save:
        try:
            data = open(os.path.join(OUT, "ui.xml"), 'rb').read()
            open(os.path.join(OUT, save + ".xml"), 'wb').write(data)
        except Exception: pass
    try: return ET.parse(os.path.join(OUT, "ui.xml")).getroot()
    except Exception as e: print("dump fail", e); return None
def nodes(root):
    out = []
    if root is None: return out
    for n in root.iter("node"):
        t = (n.get("text") or "").strip(); d = (n.get("content-desc") or "").strip()
        b = n.get("bounds") or ""
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b)
        if m: out.append((t, d, (int(m.group(1)) + int(m.group(3))) // 2,
                          (int(m.group(2)) + int(m.group(4))) // 2, b))
    return out
def texts(root): return [t for t, d, x, y, b in nodes(root) if t]
def tap(x, y, w=1.0): adb("shell", "input", "tap", str(x), str(y)); time.sleep(w)
def dismiss():
    for _ in range(3):
        root = dump(); hit = [(x, y) for t, d, x, y, b in nodes(root) if "GOT IT" in t]
        if hit: tap(hit[0][0], hit[0][1], 1.5); continue
        break
def launch(title, tmdb, tv=False, sheet=None):
    adb("shell", "am", "force-stop", "com.spytube.app"); time.sleep(1); adb("logcat", "-c")
    cmd = "am start -n com.spytube.app/.PlayerActivity --es title " + shlex.quote(title) + " --es tmdbId " + str(tmdb)
    if tv: cmd += " --ez isTv true --ei season 1 --ei episode 1"
    if sheet: cmd += " --es initialSheet " + sheet
    print(adb("shell", cmd), flush=True); time.sleep(3); dismiss()
CHIPS = ("MovieBox", "NxSha", "4KHDHub", "HDHub4U", "Stremio", "Torrent",
         "Dramachi", "DesiFlix", "Torrentio")
def rows(root):
    # Current sheet layout (run 53274969855 ui.xml): quality title
    # and chip share one line, subtitle below. e.g. quality
    # [864,482][1248,532], chip 4KHDHub [1275,495][1364,519],
    # subtitle [864,537][1536,579].
    ns = nodes(root); out = []
    for chip, x, y in [(t, x, y) for t, d, x, y, b in ns if t in CHIPS]:
        qual_c = [(abs(yy - y), t) for t, d, xx, yy, b in ns
                  if re.match(r"^(2160|1440|1080|720|540|480|360|240)p\b", t)
                  and abs(yy - y) < 45 and xx < x]
        qual = min(qual_c)[1] if qual_c else ""
        sub_c = [(yy - y, t) for t, d, xx, yy, b in ns
                 if t and t not in CHIPS and 25 < (yy - y) < 115 and xx < x
                 and not re.match(r"^(2160|1440|1080|720|540|480|360|240)p\b", t)]
        sub = min(sub_c)[1] if sub_c else ""
        if qual:
            out.append({"chip": chip, "quality": qual, "subtitle": sub,
                        "x": 1000, "y": y + 30, "chip_x": x, "chip_y": y})
    return out
def row_key(r): return (r["chip"], r["quality"], r["subtitle"])
def height(r):
    m = re.match(r"^(\d+)p\b", r["quality"]); return int(m.group(1)) if m else 0
def lang_rank(sub):
    s = sub.lower()
    if "hindi" in s: return 0
    if "multi" in s or "dual" in s: return 1
    if "english" in s: return 2
    return 3
def scroll_down(): adb("shell", "input", "swipe", "1200", "780", "1200", "330", "300"); time.sleep(1.2)
def ensure_sheet(root=None):
    if root is not None and "Video Quality" in texts(root): return root
    for attempt in range(3):
        root = dump()
        ts = texts(root)
        if "Video Quality" in ts: return root
        if "Quality" in ts:
            # Controls already visible: centre tap would hit Pause.
            tap(1251, 1001, 2.5)
        else:
            tap(1200, 540, 0.8); tap(1251, 1001, 2.5)
        root = dump()
        if "Video Quality" in texts(root): return root
    return root
def scan_all():
    seen = []; keys = set(); last_sig = None; stale = 0; empty = 0
    for i in range(90):
        root = dump()
        if "Video Quality" not in texts(root): root = ensure_sheet(root)
        rs = rows(root); sig = tuple(row_key(r) for r in rs)
        for r in rs:
            if row_key(r) not in keys:
                keys.add(row_key(r)); r = dict(r); r["swipe"] = i; seen.append(r)
        if not rs:
            empty += 1
            if empty >= 3: break
            continue
        empty = 0
        stale = stale + 1 if sig == last_sig else 0
        last_sig = sig
        if stale >= 8: break
        if stale < 3: scroll_down()
        else:
            adb("shell", "input", "swipe", "1000", "850", "1000", "300", "250"); time.sleep(1.2)
    return seen
def find_row_on_fresh_sheet(title, tmdb, tv, want):
    """Relaunch, then scan down to the exact wanted row (chip +
    quality text incl. size + subtitle). Returns row with fresh
    coordinates or None."""
    launch(title, tmdb, tv, sheet="quality"); time.sleep(55); dismiss()
    last = None; stale = 0; empty = 0
    for i in range(90):
        root = dump()
        if "Video Quality" not in texts(root): root = ensure_sheet(root)
        rs = rows(root)
        for r in rs:
            if row_key(r) == row_key(want): return r
            # Loose match for unique-chip providers: size/subtitle
            # text can change between launches (late legs re-sort).
            if want["chip"] not in ("Torrent", "MovieBox") and \
                    r["chip"] == want["chip"] and height(r) == height(want) and \
                    lang_rank(r["subtitle"]) == lang_rank(want["subtitle"]):
                return r
        sig = tuple(row_key(r) for r in rs)
        if not rs:
            empty += 1
            if empty >= 3: break
            continue
        empty = 0
        stale = stale + 1 if sig == last else 0
        last = sig
        if stale >= 8: break
        scroll_down()
    return None

FALLBACK_RE = re.compile(
    r"Stall watchdog fallback|Trying next untried|Hindi fallback|"
    r"mirror fallback|Fresh re-resolve|nextFallback|fallback to |"
    r"MovieBox 429 exhausted|Torrent exact row retry.*fallback", re.I)
def sanitize(txt):
    txt = re.sub(r'https?://([^/\s,)]+)\S*', r'<\1>', txt)
    txt = re.sub(r'magnet:\?\S+', '<magnet>', txt)
    return txt
def logcat_text():
    return sanitize(adb("logcat", "-d", timeout=120))
def line_ts(ln):
    m = re.match(r'\d\d-\d\d (\d\d):(\d\d):(\d\d)\.(\d\d\d)', ln)
    if not m: return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4)) / 1000.0
def ts_str(ts):
    if ts is None: return None
    return "%02d:%02d:%06.3f" % (int(ts // 3600), int(ts // 60) % 60, ts % 60)
def parse_positions(txt):
    pts = []
    for ln in txt.splitlines():
        m = re.search(r'Position posMs=(\d+) durMs=(\d+) playing=(\w+) state=(\d+) provider=(.+?) id=(\S+) host=(\S+) quality=(.*)', ln)
        if m:
            pts.append({"ts": line_ts(ln), "pos": int(m.group(1)), "dur": int(m.group(2)),
                        "playing": m.group(3) == "true", "state": int(m.group(4)),
                        "provider": m.group(5).strip(), "id": m.group(6),
                        "host": m.group(7), "quality": m.group(8).strip()})
    return pts
def provider_match(provider, accept):
    p = provider.lower()
    for a in accept:
        if a.endswith("*"):
            if p.startswith(a[:-1].lower()): return True
        elif p == a.lower(): return True
    return False
def analyze(txt, accept):
    pts = parse_positions(txt)
    mine = [p for p in pts if provider_match(p["provider"], accept) and p["playing"]]
    delta = (max(p["pos"] for p in mine) - min(p["pos"] for p in mine)) if len(mine) >= 2 else 0
    fallbacks = [ln[18:][:300] for ln in txt.splitlines() if FALLBACK_RE.search(ln)]
    taps = [ln[18:][:300] for ln in txt.splitlines() if "Quality row tap" in ln]
    errors = [ln[18:][:300] for ln in txt.splitlines()
              if re.search(r'Playback error|Unable|extractionFailed|Stall watchdog|403|404|429', ln)]
    by_prov = {}
    for p in mine:
        by_prov.setdefault(p["provider"], []).append(p["pos"])
    delta_by = {k: (max(v) - min(v) if len(v) >= 2 else 0) for k, v in by_prov.items()}
    tap_provider = None; tap_id = None
    for ln in txt.splitlines():
        m = re.search(r'Quality row tap provider=(\S+).*? id=(\S+)', ln)
        if m: tap_provider = m.group(1); tap_id = m.group(2)
    http_codes = {}
    for m in re.finditer(r'PlayerActivity: Playback error:.*?responseCode=(\d+)', txt):
        http_codes[m.group(1)] = http_codes.get(m.group(1), 0) + 1
    return {"positions": pts[-14:], "mine_positions_ms": [p["pos"] for p in mine][-12:],
            "exact_delta_ms": delta, "delta_by_provider_ms": delta_by,
            "tap_provider": tap_provider, "tap_id": tap_id, "http_error_codes": http_codes,
            "providers_seen": sorted(set(p["provider"] for p in pts)),
            "fallback_markers": fallbacks[-8:], "tap_log": taps[-3:],
            "error_lines": errors[-10:]}
def wait_exact(name, accept, seconds):
    """Poll logcat; early-exit once exact provider advances >4s
    with no fallback marker. Full wait otherwise."""
    shot(name + "-a"); t0 = time.time(); info = None
    while time.time() - t0 < seconds:
        time.sleep(12); dismiss()
        info = analyze(logcat_text(), accept)
        print(name, "poll delta", info["exact_delta_ms"], "providers",
              info["providers_seen"], "fallback", len(info["fallback_markers"]), flush=True)
        if info["exact_delta_ms"] > 4000 and not info["fallback_markers"]:
            break
        if info["fallback_markers"] and info["providers_seen"] and \
                not any(provider_match(p, accept) for p in info["providers_seen"][-1:]):
            # Fell back elsewhere; keep a short tail for evidence then stop.
            time.sleep(10); info = analyze(logcat_text(), accept); break
    root = dump()
    if "Quality" not in texts(root):
        tap(1200, 540, 1.0); root = dump()
    ts = texts(root); hb = shot(name + "-controls")
    info = analyze(logcat_text(), accept)
    info["ui_texts"] = ts[:20]; info["shot_controls"] = hb
    return info
def save_log(name):
    txt = logcat_text()
    with open(os.path.join(OUT, name + "-log.txt"), "w") as f: f.write(txt)
    return txt
def attempt(name, title, tmdb, tv, want, accept, wait_s=85):
    row = find_row_on_fresh_sheet(title, tmdb, tv, want)
    if not row:
        shot(name + "-row-not-found"); save_log(name)
        r = {"test": name, "result": "row-not-found-on-relaunch", "want": want}
        RESULTS.append(r); print(name, "RESULT", json.dumps(r), flush=True); return r
    # Re-confirm coordinates: late legs re-sort the sheet and a
    # stale y taps the neighbouring row (run 53276273996 try2/3).
    root = dump()
    for r in rows(root):
        if row_key(r) == row_key(row):
            row = r; break
    print(name, "tap row", row, flush=True)
    adb("logcat", "-c"); tap(row["x"], row["y"], 3)
    info = wait_exact(name, accept, wait_s)
    save_log(name)
    # Dramachi rows carry chip/tap provider MovieBox but id
    # dramachi-* and Position provider Dramachi (run 53316685890).
    tap_ok = bool(info.get("tap_provider") and provider_match(info["tap_provider"], accept)) or \
        bool(info.get("tap_id") and any(info["tap_id"].lower().startswith(a.rstrip("*").lower() + "-")
                                        for a in accept))
    exact = bool(info["tap_log"] and tap_ok and info["exact_delta_ms"] > 4000
                 and not info["fallback_markers"])
    r = {"test": name, "result": "PASS" if exact else "FAIL", "row": row,
         "accept": accept, **info}
    RESULTS.append(r)
    print(name, "RESULT", json.dumps({k: r[k] for k in
          ("result", "row", "exact_delta_ms", "providers_seen", "fallback_markers")}), flush=True)
    return r
def analyze_auto(txt):
    """Auto fallback timing from logcat timestamps.

    Start: first Auto Playback error (explicit=false) or Stall
    watchdog line. End: first playing=true Position of a different
    provider/id than the pre-error source, in a run that then
    advances >4000ms. Also reports when +4000ms was confirmed.
    """
    pts = parse_positions(txt)
    start = None; start_line = None; fb_ts = None; fb_line = None
    http_codes = {}
    for ln in txt.splitlines():
        ts = line_ts(ln)
        if ts is None: continue
        m = re.search(r'PlayerActivity: Playback error:.*?responseCode=(\d+)', ln)
        if m: http_codes[m.group(1)] = http_codes.get(m.group(1), 0) + 1
        if start is None and (("PlayerActivity: Playback error" in ln and "explicit=false" in ln)
                              or "Stall watchdog" in ln):
            start = ts; start_line = ln[18:][:300]
        if start is not None and fb_ts is None and ts >= start and FALLBACK_RE.search(ln):
            fb_ts = ts; fb_line = ln[18:][:300]
    out = {"trigger_ts": ts_str(start), "trigger_line": start_line,
           "fallback_marker_ts": ts_str(fb_ts), "fallback_marker_line": fb_line,
           "http_error_codes": http_codes,
           "providers_seen": sorted(set(p["provider"] for p in pts))}
    if start is None:
        play = [p for p in pts if p["playing"]]
        out["auto_delta_ms"] = (max(p["pos"] for p in play) - min(p["pos"] for p in play)) if len(play) >= 2 else 0
        out["result"] = "not-triggered"
        return out
    pre = [p for p in pts if p["ts"] is not None and p["ts"] <= start and p["provider"] != "null"]
    pre_key = (pre[-1]["provider"], pre[-1]["id"]) if pre else (None, None)
    out["pre_error_source"] = {"provider": pre_key[0], "id": pre_key[1]}
    groups = {}
    for p in pts:
        if p["playing"] and p["ts"] is not None and p["ts"] > start and (p["provider"], p["id"]) != pre_key:
            groups.setdefault((p["provider"], p["id"]), []).append(p)
    best = None
    for key, ps in groups.items():
        ps.sort(key=lambda p: p["ts"])
        if max(p["pos"] for p in ps) - min(p["pos"] for p in ps) > 4000:
            confirm = next(p for p in ps if p["pos"] - ps[0]["pos"] > 4000)
            cand = {"fallback_provider": key[0], "fallback_id": key[1],
                    "first_playing_ts": ts_str(ps[0]["ts"]),
                    "error_to_first_playing_s": round(ps[0]["ts"] - start, 3),
                    "confirmed_advancing_ts": ts_str(confirm["ts"]),
                    "error_to_confirmed_advancing_s": round(confirm["ts"] - start, 3),
                    "fallback_delta_ms": max(p["pos"] for p in ps) - min(p["pos"] for p in ps),
                    "first_pos_ms": ps[0]["pos"]}
            if best is None or cand["error_to_first_playing_s"] < best["error_to_first_playing_s"]:
                best = cand
    if best:
        out.update(best)
        out["result"] = "PASS" if best["error_to_first_playing_s"] < 10 else "FAIL"
    else:
        out["result"] = "FAIL"
        out["note"] = "error/stall triggered, no advancing fallback run yet"
    return out
def auto_fallback_test():
    name = "auto-fallback"
    launch("Deadpool & Wolverine", 533535, False, sheet=None)
    info = None; t0 = time.time()
    while time.time() - t0 < 180:
        time.sleep(10); dismiss()
        info = analyze_auto(logcat_text())
        print(name, "poll", json.dumps(info), flush=True)
        if info["result"] in ("PASS", "FAIL") and info.get("fallback_provider"):
            break
        if info["result"] == "not-triggered" and info.get("auto_delta_ms", 0) > 8000:
            break
    shot(name + "-controls")
    info = analyze_auto(logcat_text()); save_log(name)
    r = {"test": name, **info}
    RESULTS.append(r)
    print(name, "RESULT", json.dumps(r), flush=True)
    return r
def candidates(seen, rank):
    cands = [(rank(r), r) for r in seen]
    cands = [(k, r) for k, r in cands if k is not None]
    cands.sort(key=lambda kr: kr[0])
    return [r for k, r in cands]
def rank_chip(chip, prefer_h=1080, avoid_h=()):
    def rank(r):
        if r["chip"] != chip: return None
        h = height(r)
        return (lang_rank(r["subtitle"]), 9 if h in avoid_h else 0, abs(h - prefer_h))
    return rank
def rank_moviebox(r):
    if r["chip"] != "MovieBox": return None
    # 540p Hindi MovieBox-chip rows are Dramachi origin; avoid.
    pen = {480: 0, 720: 1, 1080: 2, 360: 3, 2160: 4, 540: 9}.get(height(r), 5)
    return (lang_rank(r["subtitle"]), pen)
def rank_dramachi(r):
    if r["chip"] not in ("MovieBox", "Dramachi"): return None
    if height(r) != 540: return None
    if "hindi" not in r["subtitle"].lower(): return None
    return (0 if r["chip"] == "Dramachi" else 1,)
def rank_torrent_pool(r):
    if r["chip"] != "Torrent": return None
    return (lang_rank(r["subtitle"]), -height(r))

def seek_and_label(root):
    seek = None; labels = {}
    for t, d, x, y, b in nodes(root):
        if d == "Seek": seek = b
        if t in ("Fit", "Zoom", "Fill"): labels[t] = (x, y, b)
    return seek, labels
def fit_test():
    name = "fit-zoom-fill"
    launch("Deadpool & Wolverine", 533535, False, sheet=None)
    playing = False
    for i in range(7):
        time.sleep(12); dismiss()
        pts = parse_positions(logcat_text())
        if any(p["playing"] and p["pos"] > 0 for p in pts): playing = True; break
    # Pause first: controls auto-hide in 3.5s while playing and a
    # uiautomator dump takes longer than that on this emulator.
    # Paused, controls stay and dumps/screenshots are stable.
    paused = False
    for i in range(6):
        tap(1200, 540, 0.9)
        root = dump()
        descs = [d for t, d, x, y, b in nodes(root) if d]
        print(name, "pause try", i, descs, flush=True)
        if "Play" in descs:
            paused = True; break
        if "Pause" in descs:
            tap(1200, 540, 1.0)
            root = dump()
            descs = [d for t, d, x, y, b in nodes(root) if d]
            if "Play" in descs:
                paused = True; break
    steps = []
    for expect in ("Fit", "Zoom", "Fill", "Fit"):
        root = dump(save=name + "-" + expect.lower() + "-ui")
        seek, labels = seek_and_label(root)
        shot(name + "-" + expect.lower())
        steps.append({"mode": expect, "seek_bounds": seek,
                      "label_bounds": labels.get(expect, (None, None, None))[2],
                      "labels_seen": sorted(labels.keys())})
        print(name, expect, "seek", seek, "labels", labels, flush=True)
        if expect not in labels or len(steps) == 4:
            break
        x, y, b = labels[expect]; tap(x, y, 1.5)
    bounds = [s["seek_bounds"] for s in steps]
    fixed = bool(len(steps) == 4 and all(bounds) and len(set(bounds)) == 1
                 and all(s["mode"] in s["labels_seen"] for s in steps))
    r = {"test": name, "result": "PASS" if fixed else "FAIL",
         "auto_playing": playing, "paused": paused, "steps": steps,
         "seek_bounds_fixed": fixed}
    RESULTS.append(r); save_log(name)
    print(name, "RESULT", json.dumps(r), flush=True)
    return r
def torrent_cache_listing(tag):
    out = adb("shell", "ls -la /data/data/com.spytube.app/cache 2>&1; "
              "du -sk /data/data/com.spytube.app/cache/* 2>/dev/null | sort -nr | head -20; "
              "ls /sdcard/Download 2>/dev/null | head")
    print("torrent-cache", tag, out[:2000], flush=True)
    return out[:4000]
def main():
    print(adb("root"), flush=True); time.sleep(2)
    print(adb("install", "-r", "app-release.apk", timeout=180), flush=True)
    for p in ["android.permission.POST_NOTIFICATIONS",
              "android.permission.BLUETOOTH_CONNECT",
              "android.permission.NEARBY_WIFI_DEVICES"]:
        adb("shell", "pm", "grant", "com.spytube.app", p)
    # --- Deadpool sheet scan (all providers) ---
    launch("Deadpool & Wolverine", 533535, False, sheet="quality")
    time.sleep(50); dismiss(); shot("deadpool-sheet-top")
    seen = scan_all()
    counts = {}
    for r in seen: counts[r["chip"]] = counts.get(r["chip"], 0) + 1
    print("deadpool seen counts", counts, flush=True)
    print("deadpool seen", json.dumps(seen), flush=True)
    RESULTS.append({"test": "deadpool-sheet-scan", "counts": counts, "seen": seen})
    with open(os.path.join(OUT, "results.json"), "w") as f: json.dump(RESULTS, f, indent=1)
    # --- Auto fallback timing (error/stall to advancing fallback) ---
    auto_fallback_test()
    with open(os.path.join(OUT, "results.json"), "w") as f: json.dump(RESULTS, f, indent=1)
    # --- Exact taps, one provider at a time. Fallback playback
    # never counts: attempt() disqualifies any fallback marker. ---
    plan = [
        ("moviebox", rank_moviebox, ["MovieBox"], 95, 2),
        ("nxsha", rank_chip("NxSha", 1080), ["NxSha*"], 85, 2),
        ("4khdhub", rank_chip("4KHDHub", 1080), ["4KHDHub"], 95, 2),
        ("hdhub4u", rank_chip("HDHub4U", 1080), ["HDHub4U"], 95, 2),
        ("stremio-desiflix", rank_chip("DesiFlix", 720), ["DesiFlix"], 95, 2),
        ("torrentio", rank_chip("Torrentio", 720), ["Torrentio"], 95, 2),
    ]
    for name, rank, accept, wait_s, max_attempts in plan:
        cands = candidates(seen, rank)
        if name == "moviebox":
            cands = [r for r in cands if height(r) in (480, 360)] or cands
        if not cands:
            RESULTS.append({"test": name, "result": "absent", "counts": counts})
            print(name, "ABSENT counts", counts, flush=True); continue
        for ai, want in enumerate(cands[:max_attempts]):
            r = attempt(name if ai == 0 else name + "-try" + str(ai + 1),
                        "Deadpool & Wolverine", 533535, False, want, accept, wait_s)
            if r["result"] == "PASS": break
        with open(os.path.join(OUT, "results.json"), "w") as f: json.dump(RESULTS, f, indent=1)
    # --- Torrent (non-Torrentio): 720p Hindi seeders row first,
    # then English 2160 rows (torrent-search origin). ---
    pool_all = candidates(seen, rank_torrent_pool)
    pool = [r for r in pool_all if height(r) == 720 and lang_rank(r["subtitle"]) == 0]
    pool += [r for r in pool_all if height(r) == 2160 and lang_rank(r["subtitle"]) == 2]
    pool += pool_all
    seen_keys = set(); pool2 = []
    for r in pool:
        if row_key(r) not in seen_keys:
            seen_keys.add(row_key(r)); pool2.append(r)
    found = {}
    # A Torrentio-chip PASS above already covers Torrentio.
    for r in RESULTS:
        if r.get("test", "").startswith("torrentio") and r.get("result") == "PASS":
            found["Torrentio"] = r["test"]
    for ai, want in enumerate(pool2[:4]):
        name = "torrent-try" + str(ai + 1)
        r = attempt(name, "Deadpool & Wolverine", 533535, False, want,
                    ["Torrent", "Torrentio"], 95)
        r["torrent_cache_during"] = torrent_cache_listing(name)
        # Exact only for the tapped provider, its own delta, and
        # no fallback marker. The other provider advancing after a
        # fallback is recorded in the attempt but never counted.
        prov = r.get("tap_provider")
        if prov in ("Torrent", "Torrentio") and r.get("result") == "PASS":
            found[prov] = name
        if "Torrent" in found and "Torrentio" in found: break
        with open(os.path.join(OUT, "results.json"), "w") as f: json.dump(RESULTS, f, indent=1)
    RESULTS.append({"test": "torrent-found", "found_advancing": found})
    adb("shell", "input", "keyevent", "4"); time.sleep(3)
    RESULTS.append({"test": "torrent-cache-after-exit",
                    "listing": torrent_cache_listing("after-exit")})
    # --- Dramachi: Deadpool sheet first, then Squid Game S1E1 ---
    dram_done = False
    cands_dp = candidates(seen, rank_dramachi)
    if cands_dp:
        r = attempt("dramachi-deadpool", "Deadpool & Wolverine", 533535, False,
                    cands_dp[0], ["Dramachi"], 85)
        dram_done = r["result"] == "PASS"
    for pass_i in range(2 if not dram_done else 0):
        launch("Squid Game", 93405, True, sheet="quality")
        time.sleep(90); dismiss(); shot("squid-sheet-top-" + str(pass_i))
        seen_sq = scan_all()
        counts_sq = {}
        for r in seen_sq: counts_sq[r["chip"]] = counts_sq.get(r["chip"], 0) + 1
        print("squid seen counts", counts_sq, flush=True)
        print("squid seen", json.dumps(seen_sq), flush=True)
        RESULTS.append({"test": "squid-sheet-scan-" + str(pass_i),
                        "counts": counts_sq, "seen": seen_sq})
        cands = candidates(seen_sq, rank_dramachi)
        if cands:
            attempt("dramachi", "Squid Game", 93405, True, cands[0],
                    ["Dramachi"], 85)
            break
        if pass_i == 1:
            RESULTS.append({"test": "dramachi", "result": "absent",
                            "counts": counts_sq})
            print("dramachi ABSENT", counts_sq, flush=True)
    with open(os.path.join(OUT, "results.json"), "w") as f: json.dump(RESULTS, f, indent=1)
    print("SUMMARY", json.dumps([{"test": r.get("test"), "result": r.get("result"),
          "delta": r.get("exact_delta_ms"), "tap_provider": r.get("tap_provider"),
          "providers": r.get("providers_seen"), "http": r.get("http_error_codes"),
          "auto_s": r.get("error_to_first_playing_s"),
          "auto_provider": r.get("fallback_provider")}
          for r in RESULTS]), flush=True)
    print("done", flush=True)
if __name__ == "__main__":
    main()
