#!/usr/bin/env python3
"""NxSha rows proof: download sheet + player quality list on the exact R8 APK."""
import json, os, re, subprocess, sys, time
import xml.etree.ElementTree as ET

OUT = sys.argv[1]
PKG = "com.spytube.app"
os.makedirs(OUT, exist_ok=True)
verdict = {"download_nxsha": False, "player_nxsha": False, "notes": []}
step = 0

def adb(*a, timeout=60):
    return subprocess.run(["adb", *a], capture_output=True, text=True, timeout=timeout)

def dump():
    adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
    out = adb("exec-out", "cat", "/sdcard/ui.xml").stdout
    try:
        return ET.fromstring(out)
    except Exception:
        return None

def texts(root):
    seen = []
    if root is None:
        return seen
    for node in root.iter("node"):
        for v in ((node.get("text") or "").strip(), (node.get("content-desc") or "").strip()):
            if v and v not in seen:
                seen.append(v)
    return seen

def center(bounds):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return ((x1 + x2) // 2, (y1 + y2) // 2)

def find(root, needle, contains=True, exact=False):
    if root is None:
        return None
    for node in root.iter("node"):
        t = ((node.get("text") or "") + " " + (node.get("content-desc") or "")).strip()
        hit = (t.lower() == needle.lower()) if exact else (needle.lower() in t.lower())
        if hit:
            c = center(node.get("bounds"))
            if c:
                return c
    return None

def tap(c, wait=1.5):
    adb("shell", "input", "tap", str(c[0]), str(c[1]))
    time.sleep(wait)

def screen():
    out = adb("shell", "wm", "size").stdout
    m = re.search(r"(\d+)x(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)

def shot(name):
    global step
    step += 1
    path = os.path.join(OUT, f"{step:02d}-{name}.png")
    with open(path, "wb") as fh:
        fh.write(subprocess.run(["adb", "exec-out", "screencap", "-p"],
                                 capture_output=True, timeout=30).stdout)
    verdict["notes"].append(f"shot {os.path.basename(path)} texts={texts(dump())[:30]}")
    return path

def swipe(x1, y1, x2, y2, ms=400):
    adb("shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(ms))
    time.sleep(1.5)

def foreground_activity():
    out = adb("shell", "dumpsys", "activity", "activities").stdout
    for line in out.splitlines():
        if "topResumedActivity" in line or "ResumedActivity" in line:
            m = re.search(r"com\.spytube\.app/([\w.]+)", line)
            if m:
                return m.group(1).split(".")[-1]
    return ""

def dismiss(root):
    for _ in range(5):
        tapped = False
        for label in ("Wait", "Start Watching", "GOT IT", "Got it", "OK", "Later", "Skip"):
            c = find(root, label, exact=(label != "Start Watching"))
            if c:
                tap(c, 2)
                root = dump()
                tapped = True
                break
        if not tapped:
            break
    return root

def expand_navbar(root):
    if find(root, "Search", exact=True):
        return root
    w, h = screen()
    swipe(w // 2, int(h * 0.5), w // 2, int(h * 0.85), 300)
    root = dump()
    if any(x in texts(root) for x in ("Flashlight", "Bluetooth")):
        adb("shell", "input", "keyevent", "4")
        time.sleep(1.5)
        root = dump()
    return root

def poll_nxsha(seconds, scroll=True, landscape=False):
    """Poll current sheet/list texts for an NxSha row, scrolling the list."""
    w, h = screen()
    deadline = time.time() + seconds
    seen = []
    while time.time() < deadline:
        t = texts(dump())
        seen = t
        if any("nxsha" in x.lower() for x in t):
            return True, t
        if scroll and landscape:
            # wm size reports portrait; the player sheet is landscape.
            swipe(h // 2, int(w * 0.80), h // 2, int(w * 0.35), 400)
        elif scroll:
            swipe(w // 2, int(h * 0.80), w // 2, int(h * 0.45), 400)
        else:
            time.sleep(3)
    return False, seen

def main():
    for perm in ("android.permission.ACCESS_FINE_LOCATION",
                 "android.permission.ACCESS_COARSE_LOCATION",
                 "android.permission.POST_NOTIFICATIONS",
                 "android.permission.NEARBY_WIFI_DEVICES"):
        adb("shell", "pm", "grant", PKG, perm)
    print("devices:", adb("devices").stdout, flush=True)
    print("boot:", adb("shell", "getprop", "sys.boot_completed").stdout, flush=True)
    adb("logcat", "-c")
    out = adb("shell", "am", "start", "-n", PKG + "/.SplashActivity")
    print("am start:", out.stdout, out.stderr, flush=True)
    root = None
    for i in range(15):
        time.sleep(3)
        root = dismiss(dump())
        t = texts(root)
        pid = adb("shell", "pidof", PKG).stdout.strip()
        print(f"launch poll {i}: act={foreground_activity()} pid={pid} texts={t[:15]}", flush=True)
        if i == 2:
            win = adb("shell", "dumpsys", "window", "windows").stdout
            focus = [ln.strip() for ln in win.splitlines() if "mCurrentFocus" in ln or "mFocusedApp" in ln]
            print(f"window focus: {focus}", flush=True)
            adb("shell", "screencap", "-p", "/sdcard/nx-home.png")
            ls = adb("shell", "ls", "-l", "/sdcard/nx-home.png", "/sdcard/ui.xml").stdout
            print(f"device files: {ls}", flush=True)
        if any(x in t for x in ("Top 10", "Welcome to SPYTube")) or find(root, "Search", exact=True):
            break
        if i == 6:
            adb("shell", "am", "start", "-n", PKG + "/.SplashActivity")
    shot("home")
    c = None
    for attempt in range(4):
        root = expand_navbar(dump())
        c = find(root, "Search", exact=True) or find(root, "Search")
        print(f"search tab attempt {attempt}: {c} texts={texts(root)[:20]}", flush=True)
        if c:
            break
        time.sleep(3)
    if not c:
        verdict["notes"].append(f"no Search tab: {texts(root)[:25]}")
        return finish()
    tap(c, 2.5)
    root = dump()
    c = find(root, "Search movies") or (screen()[0] // 2, int(screen()[1] * 0.12))
    tap(c, 1)
    adb("shell", "input", "text", "Deadpool%20Wolverine")
    time.sleep(6)
    root = shot("search-results") and dump()
    w, h = screen()
    tapped = False
    if root is not None:
        for node in root.iter("node"):
            desc = (node.get("text") or "") + " " + (node.get("content-desc") or "")
            if "Deadpool" in desc:
                c = center(node.get("bounds"))
                if c and c[1] > h * 0.15:
                    tap(c, 5)
                    tapped = True
                    break
    if not tapped:
        verdict["notes"].append(f"no Deadpool result: {texts(root)[:25]}")
        return finish()
    root = dismiss(dump())
    shot("detail")
    time.sleep(5)  # prefetch warms extraction

    # ---- Download sheet ----
    nodes = []
    root = dump()
    if root is not None:
        for node in root.iter("node"):
            t = (node.get("text") or "").strip()
            d = (node.get("content-desc") or "").strip()
            if t == "Download" or d == "Download" or d.startswith("Download "):
                c = center(node.get("bounds"))
                if c:
                    nodes.append(c)
    if not nodes:
        verdict["notes"].append(f"no Download node: {texts(root)[:25]}")
    else:
        tap(sorted(nodes, key=lambda c: c[1])[0], 3)
        # Wait for the sheet, then poll rows for NxSha while scrolling.
        deadline = time.time() + 150
        sheet = False
        while time.time() < deadline:
            t = texts(dump())
            if any("Select Quality" in x for x in t):
                sheet = True
                break
            if any("No Downloads Found" in x for x in t):
                break
            time.sleep(4)
        verdict["notes"].append(f"download sheet shown={sheet}")
        if sheet:
            w, h = screen()
            swipe(w // 2, int(h * 0.82), w // 2, int(h * 0.30), 400)
            shot("download-sheet")
            ok, t = poll_nxsha(90)
            verdict["download_nxsha"] = ok
            verdict["notes"].append(f"download poll nxsha={ok} texts={t[:40]}")
            shot("download-sheet-nxsha" if ok else "download-sheet-no-nxsha")
        adb("shell", "input", "keyevent", "4")
        time.sleep(2)

    # ---- Player quality list ----
    root = dump()
    play = None
    if root is not None:
        for node in root.iter("node"):
            t = (node.get("text") or "").strip()
            d = (node.get("content-desc") or "").strip()
            if "trailer" in (t + " " + d).lower():
                continue
            if t.lower().endswith("play"):
                play = center(node.get("bounds"))
                break
    if not play:
        verdict["notes"].append(f"no Play pill: {texts(root)[:25]}")
        return finish()
    tap(play, 3)
    deadline = time.time() + 90
    in_player = False
    while time.time() < deadline:
        act = foreground_activity()
        t = texts(dump())
        print(f"player poll act={act} texts={t[:15]}", flush=True)
        if act == "PlayerActivity" or any(x in t for x in ("Speed", "Quality", "Next Episode")):
            in_player = True
            break
        # Extraction can take a while; if detail is gone and no dialog
        # is up, assume the player owns the screen and probe controls.
        if act == "" and "Deadpool & Wolverine" not in t and time.time() > deadline - 60:
            in_player = True
            break
        time.sleep(3)
    verdict["notes"].append(f"player foreground={in_player} act={foreground_activity()}")
    if in_player:
        time.sleep(25)  # let late sources merge into the quality list
        shot("player")
        w, h = screen()
        # Landscape: tap center of the actual frame via wm size swap.
        tap((h // 2, w // 2), 1.5)
        root = dismiss_player(dump())
        q = None
        for attempt in range(4):
            root = dismiss_player(dump())
            for needle in ("Quality", "1080p", "720p", "480p", "Auto", "1080", "720"):
                q = find(root, needle)
                if q:
                    break
            print(f"quality attempt {attempt}: {q} texts={texts(root)[:30]}", flush=True)
            if q:
                break
            tap((h // 2, int(w * 0.85)), 1.5)
            tap((h // 2, w // 2), 1.5)
        verdict["notes"].append(f"quality button={q} texts={texts(root)[:30]}")
        if q:
            tap(q, 2.5)
            shot("player-quality")
            ok, t = poll_nxsha(90, landscape=True)
            verdict["player_nxsha"] = ok
            verdict["notes"].append(f"player poll nxsha={ok} texts={t[:40]}")
            shot("player-quality-nxsha" if ok else "player-quality-no-nxsha")
    finish()

def dismiss_player(root):
    for _ in range(3):
        c = (find(root, "GOT IT", exact=True) or find(root, "Wait", exact=True)
             or find(root, "DENY", exact=True) or find(root, "Deny", exact=True))
        if not c:
            break
        tap(c, 1.5)
        root = dump()
    return root

def finish():
    with open(os.path.join(OUT, "verdict.json"), "w") as fh:
        json.dump(verdict, fh, indent=2)
    try:
        adb("shell", "logcat -b main -d -t 8000 > /sdcard/nx-logcat.txt", timeout=30)
        full = adb("exec-out", "cat", "/sdcard/nx-logcat.txt", timeout=30).stdout
    except Exception as e:
        full = f"logcat failed: {e}"
    with open(os.path.join(OUT, "logcat.txt"), "w") as fh:
        fh.write(full)
    nx = [ln for ln in full.splitlines() if "NxSha" in ln]
    with open(os.path.join(OUT, "nxsha-logcat.txt"), "w") as fh:
        fh.write("\n".join(nx))
    verdict["crash"] = "FATAL EXCEPTION" in full
    verdict["nxsha_log_lines"] = nx[-40:]
    with open(os.path.join(OUT, "verdict.json"), "w") as fh:
        json.dump(verdict, fh, indent=2)
    print(json.dumps({k: verdict[k] for k in ("download_nxsha", "player_nxsha", "crash")}))
    for ln in nx[-20:]:
        print(ln)

if __name__ == "__main__":
    main()
