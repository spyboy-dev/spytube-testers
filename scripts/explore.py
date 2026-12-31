#!/usr/bin/env python3
"""SPYTube persona explorer v2: drives adb through the main flows,
screenshotting every step and dumping the UI hierarchy.

Usage: explore.py <outdir> <persona-name>
"""
import json
import os
import re
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

OUT = sys.argv[1]
PERSONA = sys.argv[2]
DOWNLOAD_ONLY = len(sys.argv) > 3 and sys.argv[3] == "download-only"
CHANGED_ONLY = len(sys.argv) > 3 and sys.argv[3] == "changed-only"
LOADING_ONLY = len(sys.argv) > 3 and sys.argv[3] == "loading-only"
PKG = "com.spytube.app"
os.makedirs(OUT, exist_ok=True)
log = []
step_no = 0


def sh(*args, timeout=60):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def adb(*args, timeout=60):
    return sh("adb", *args, timeout=timeout)


def foreground():
    """Return (package, activity) of the resumed activity, ('', '') if unknown.

    Run 49751867111: fg was '' in every steps.json and the player poll
    timed out in 17 of 17 personas even though the Play tap landed
    (detail dumps show it). The window-dumpsys same-line regex matches
    nothing on current output. `dumpsys activity activities` carries
    `topResumedActivity=ActivityRecord{... com.spytube.app/...}` and
    `ResumedActivity:` lines; parse those first, window focus second."""
    out = adb("shell", "dumpsys", "activity", "activities").stdout
    for key in ("topResumedActivity", "ResumedActivity"):
        for line in out.splitlines():
            if key in line:
                m = re.search(r"([\w.]+)/([\w.]+)", line)
                if m:
                    return m.group(1), m.group(2).split(".")[-1] \
                        if "/" in m.group(0) else m.group(2)
    out = adb("shell", "dumpsys", "window", "windows").stdout
    for line in out.splitlines():
        if "mCurrentFocus" in line or "mFocusedApp" in line:
            m = re.search(r"([\w.]+)/([A-Za-z0-9_.]+)", line)
            if m:
                return m.group(1), m.group(2)
    return "", ""


def foreground_pkg():
    return foreground()[0]


def png_size(path):
    try:
        with open(path, "rb") as fh:
            data = fh.read(24)
        if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", data[16:24])
    except Exception:
        pass
    return screen_size()


def ensure_app():
    if foreground_pkg() != PKG:
        adb("shell", "monkey", "-p", PKG, "-c", "android.intent.category.LAUNCHER", "1")
        time.sleep(4)


def wait_for_app():
    """Poll dumps until our package is foreground with app-only texts.

    Rule 213 recorded this poll but the driver still launched once and
    shot the launcher (run 49848044042 pixel6-a31 pre-tabs fg=launcher,
    all four tabs logged missing). The launcher also carries a Home
    icon label, so Home alone is not evidence: require our package
    plus a Top 10 header or the welcome copy. Relaunch once inside
    the poll when the launcher still owns the screen."""
    root = None
    relaunched = False
    for _ in range(12):
        root = dump_ui()
        t = texts(root)
        if foreground_pkg() == PKG and any(
                x in t for x in ("Top 10", "Welcome to SPYTube")):
            return root
        if not relaunched:
            relaunched = True
            ensure_app()
        time.sleep(2)
    return root


def shot(name):
    global step_no
    step_no += 1
    path = os.path.join(OUT, f"{step_no:02d}-{name}.png")
    for _ in range(3):
        try:
            with open(path, "wb") as fh:
                fh.write(subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True, timeout=30).stdout)
        except Exception:
            pass
        if os.path.getsize(path) < 20000:
            # exec-out screencap returns 0 bytes on some API 33+ images;
            # capture to device file and pull instead.
            try:
                subprocess.run(["adb", "shell", "screencap", "-p", "/sdcard/shot.png"], capture_output=True, timeout=30)
                subprocess.run(["adb", "pull", "/sdcard/shot.png", path], capture_output=True, timeout=30)
            except Exception:
                pass
        # A near-black frame means the capture raced an activity transition
        # (dark persona home shot in run 49737614208 was a 15KB black PNG).
        # Wait and retake once instead of filing a blank step.
        if os.path.getsize(path) >= 20000:
            break
        time.sleep(2)
    dump = dump_ui()
    log.append({"step": step_no, "name": name, "shot": os.path.basename(path),
                "fg": foreground_pkg(), "texts": texts(dump)[:40]})
    return dump


def dump_ui():
    for _ in range(4):
        adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
        out = adb("exec-out", "cat", "/sdcard/ui.xml").stdout
        try:
            return ET.fromstring(out)
        except Exception:
            time.sleep(2)
    return None


def texts(root):
    if root is None:
        return []
    seen = []
    for node in root.iter("node"):
        for v in ((node.get("text") or "").strip(), (node.get("content-desc") or "").strip()):
            if v and v not in seen:
                seen.append(v)
    return seen


def bounds_center(b):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b or "")
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return ((x1 + x2) // 2, (y1 + y2) // 2)


def find(root, *needles, contains=False):
    if root is None:
        return None
    for node in root.iter("node"):
        t = (node.get("text") or "") + " " + (node.get("content-desc") or "")
        for n in needles:
            if (n.lower() in t.lower()) if contains else (t.strip().lower() == n.lower()):
                c = bounds_center(node.get("bounds"))
                if c:
                    return c
    return None


def tap(x, y):
    adb("shell", "input", "tap", str(x), str(y))
    time.sleep(1.2)


def tap_text(root, *needles, contains=False):
    c = find(root, *needles, contains=contains)
    if c:
        tap(*c)
        return True
    return False


def tap_play_pill(root):
    """Tap the hero Play pill, never the trailer circle (rule 238).

    Detail dumps list 'Play trailer' (center trailer circle) before
    the Play pill, so contains-matching 'Play' opened TrailerActivity
    in every persona (run 49946208182 logcat) and the player stayed
    unverified. Match the pill by its text field, exclude any node
    mentioning trailer, prefer text ending in Play."""
    if root is None:
        return False
    best = None
    for node in root.iter("node"):
        t = (node.get("text") or "").strip()
        d = (node.get("content-desc") or "").strip()
        if "trailer" in (t + " " + d).lower():
            continue
        if "play" in t.lower():
            c = bounds_center(node.get("bounds"))
            if not c:
                continue
            if t.lower().endswith("play"):
                tap(*c)
                return True
            if best is None:
                best = c
    if best:
        tap(*best)
        return True
    return False


def screen_size():
    out = adb("shell", "wm", "size").stdout
    m = re.search(r"(\d+)x(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)


def gfxinfo(tag):
    out = adb("shell", "dumpsys", "gfxinfo", PKG).stdout
    keep = [ln.strip() for ln in out.splitlines() if any(k in ln for k in (
        "Total frames rendered", "Janky frames", "50th percentile",
        "90th percentile", "95th percentile", "99th percentile",
        "Number Missed Vsync", "Number High input latency",
        "Number Slow UI thread", "Number Slow bitmap uploads",
        "Number Slow issue draw commands"))]
    with open(os.path.join(OUT, f"gfxinfo-{tag}.txt"), "w") as fh:
        fh.write("\n".join(keep) + "\n\n" + out)
    log.append({"note": f"gfxinfo {tag}: " + "; ".join(keep)})
    print(f"gfxinfo {tag}:", "; ".join(keep))
    return keep


def swipe_up():
    w, h = screen_size()
    adb("shell", "input", "swipe", str(w // 2), str(int(h * 0.75)), str(w // 2), str(int(h * 0.3)), "300")
    time.sleep(1.2)


def swipe_down():
    w, h = screen_size()
    adb("shell", "input", "swipe", str(w // 2), str(int(h * 0.3)), str(w // 2), str(int(h * 0.75)), "300")
    time.sleep(1.2)


def expand_navbar(root):
    """Icon-only tab bar minimizes on scroll and minimized tabs clear
    their semantics, so tab content descriptions vanish from the dump.
    Expand the pill first: tap the small clickable node at bottom left,
    else scroll up (the app expands on upward scroll). Returns a fresh
    dump once an exact tab description is visible, else the last dump.
    Run 49383289479: contains matching tapped the Top 10 Movies header
    and 12 of 16 personas never left Home."""
    if find(root, "Movies") or find(root, "Offline"):
        return root
    w, h = screen_size()
    if root is not None:
        for node in root.iter("node"):
            if node.get("clickable") != "true":
                continue
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds") or "")
            if not m:
                continue
            x1, y1, x2, y2 = map(int, m.groups())
            # Minimized pill sits centered (run 49737614208 home-scroll);
            # the old x1 < 0.2w condition only matched a left-edge node.
            centered_pill = w * 0.3 < x1 and x2 < w * 0.7
            if (x1 < w * 0.2 or centered_pill) and y1 > h * 0.75 and (x2 - x1) < w * 0.35 and (y2 - y1) < h * 0.1:
                tap((x1 + x2) // 2, (y1 + y2) // 2)
                time.sleep(1.5)
                root = dump_ui()
                if find(root, "Movies") or find(root, "Offline"):
                    return root
                break
    for _ in range(3):
        # Finger-down swipe starting mid-screen: starting near the top
        # edge opened the system shade instead (dark persona, run
        # 49737614208 pre-tabs shot was the notification shade).
        adb("shell", "input", "swipe", str(w // 2), str(int(h * 0.5)),
            str(w // 2), str(int(h * 0.85)), "300")
        time.sleep(1.2)
        root = dump_ui()
        if any(t in texts(root) for t in ("Flashlight", "Bluetooth")):
            adb("shell", "input", "keyevent", "4")
            time.sleep(1.5)
            root = dump_ui()
        if find(root, "Movies") or find(root, "Offline"):
            break
    return root


def dismiss_dialogs(root, system_only=False):
    # Loop: a system ANR dialog ("Wait") can sit over the app welcome
    # sheet ("Start Watching"), so one tap is not enough. Run
    # 49276483691 lost home-scroll/detail/context-menu shots to that.
    # system_only=True is mandatory inside the player: its back buttons
    # carry content-desc "Close" (PlayerActivity.kt), and the generic
    # label list tapped it, finishing the player before every player
    # screenshot in runs 49725136146, 49731160191 and 49737614208 (all
    # byte-identical to detail-scroll). There, only the system immersive
    # confirmation ("GOT IT") and ANR ("Wait") may be tapped.
    labels = ("GOT IT", "Wait", "ALLOW", "Allow") if system_only else (
        "Wait", "Start Watching", "GOT IT", "Got it", "OK", "Later", "Skip", "Close", "Dismiss")
    for _ in range(6):
        tapped = False
        for label in labels:
            if tap_text(root, label, contains=(label == "Start Watching")):
                time.sleep(1.5)
                root = dump_ui()
                tapped = True
                break
        if not tapped:
            break
    return root


def first_poster_tap(root):
    """Tap the first large clickable card in the lower two thirds."""
    w, h = screen_size()
    best = None
    if root is not None:
        for node in root.iter("node"):
            if node.get("clickable") != "true":
                continue
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds") or "")
            if not m:
                continue
            x1, y1, x2, y2 = map(int, m.groups())
            if (x2 - x1) > w * 0.2 and (y2 - y1) > h * 0.08 and y1 > h * 0.25:
                best = ((x1 + x2) // 2, (y1 + y2) // 2)
                break
    tap(*(best or (int(w * 0.25), int(h * 0.4))))


def unreachable(name, reason):
    log.append({"note": f"unreachable {name}: {reason}"})
    print(f"unreachable {name}: {reason}")


def tap_and_shot(root, name, *needles, contains=False, wait=2):
    if tap_text(root, *needles, contains=contains):
        time.sleep(wait)
        return shot(name)
    unreachable(name, f"no node matching {needles} in texts {texts(root)[:20]}")
    return root


def download_nodes(root):
    """Centers of every node labelled Download, top to bottom.

    On a series detail the first is the hero button, which only shows
    a toast telling the user to download individual episodes (run
    50579522126: every phone persona shot that toast and never saw
    the sheet). Episode rows carry their own Download nodes lower
    down; those open the real search and quality sheet."""
    nodes = []
    if root is not None:
        for node in root.iter("node"):
            t = (node.get("text") or "").strip()
            d = (node.get("content-desc") or "").strip()
            if t == "Download" or d == "Download" or d.startswith("Download "):
                c = bounds_center(node.get("bounds"))
                if c:
                    nodes.append(c)
    return sorted(nodes, key=lambda c: c[1])


def wait_download_sheet():
    """Poll for the quality sheet after a Download tap.

    Source search across providers takes well over the old 18s poll.
    Returns True when the sheet was shot. The sheet is dragged up to
    full height first so several ungrouped rows and the provider tag
    are visible in one frame, then scrolled once for a second shot."""
    searching_shot = False
    for _ in range(75):
        time.sleep(4)
        r = dump_ui()
        t = texts(r)
        if any("Download Quality" in x for x in t):
            w, h = screen_size()
            time.sleep(1)
            shot("download-quality-sheet")
            # Handle drag up expands centre window to full.
            title_y0 = None
            for node in (r.iter("node") if r is not None else []):
                if "Download Quality" in (node.get("text") or ""):
                    c = bounds_center(node.get("bounds"))
                    if c: title_y0 = c[1]
                    break
            if title_y0:
                hy0 = max(60, title_y0 - int(h * 0.018))
                adb("shell", "input", "swipe", str(w // 2), str(hy0),
                    str(w // 2), str(max(80, hy0 - int(h * 0.30))), "700")
                time.sleep(2)
                shot("download-quality-full")
            # Normal list swipes must scroll rows, never close sheet.
            for i in range(3):
                adb("shell", "input", "swipe", str(w // 2), str(int(h * 0.80)),
                    str(w // 2), str(int(h * 0.45)), "350")
                time.sleep(1)
            r2 = shot("download-quality-sheet-scroll")
            still_open = any("Download Quality" in x for x in texts(r2))
            log.append({"note": f"sheet still open after list scroll up: {still_open}"})
            adb("shell", "input", "swipe", str(w // 2), str(int(h * 0.45)),
                str(w // 2), str(int(h * 0.80)), "350")
            time.sleep(1)
            r3 = shot("sheet-after-list-swipe-down")
            still_open2 = any("Download Quality" in x for x in texts(r3))
            log.append({"note": f"sheet still open after list swipe down: {still_open2}"})
            gfxinfo("sheet")
            # Deliberate handle drag down must close. Handle sits above
            # the Download Quality title.
            title_y = None
            for node in (r3.iter("node") if r3 is not None else []):
                if "Download Quality" in (node.get("text") or ""):
                    c = bounds_center(node.get("bounds"))
                    if c:
                        title_y = c[1]
                    break
            if title_y:
                hy = max(60, title_y - int(h * 0.018))
                adb("shell", "input", "swipe", str(w // 2), str(hy),
                    str(w // 2), str(hy + int(h * 0.35)), "700")
                time.sleep(2)
                r4 = shot("sheet-after-handle-drag")
                closed = not any("Download Quality" in x for x in texts(r4))
                log.append({"note": f"sheet closed after handle drag: {closed} handle_y={hy} title_y={title_y}"})
                if not closed:
                    adb("shell", "input", "keyevent", "4")
                    time.sleep(1)
            else:
                adb("shell", "input", "keyevent", "4")
                time.sleep(1)
            return True
        if any("No Downloads Found" in x for x in t):
            shot("download-no-links")
            if not tap_text(dump_ui(), "OK"):
                adb("shell", "input", "keyevent", "4")
            time.sleep(1)
            return False
        if any("Searching Downloads" in x for x in t):
            if not searching_shot:
                searching_shot = True
                shot("searching-downloads-dialog")
                adb("shell", "dumpsys", "gfxinfo", PKG, "reset")
            continue
        if not searching_shot:
            # No searching dialog at all: the tap hit the series hero
            # toast or missed. Caller falls back.
            return False
    unreachable("download-quality-sheet", "picker did not appear after searching")
    if tap_text(dump_ui(), "Cancel"):
        time.sleep(1)
    return False


def download_sheet_step(root):
    """Open the download quality sheet from the current detail page.

    Series: tap an episode Download node, never the hero toast.
    Movie: tap the hero Download. If that title returns no links
    (unreleased titles return nothing by design), fall back to a
    searched released movie with known sources."""
    t = texts(root)
    nodes = download_nodes(root)
    if not nodes:
        unreachable("searching-downloads-dialog", "no Download node on detail")
        return root
    is_series = "Episodes" in t or "SERIES" in t
    target = nodes[-1] if is_series and len(nodes) > 1 else nodes[0]
    log.append({"note": f"download tap series={is_series} nodes={nodes} target={target}"})
    tap(*target)
    if wait_download_sheet():
        return dump_ui()
    # Fallback: search a released movie and download from its detail.
    log.append({"note": "download fallback: searching Deadpool"})
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1)
    adb("shell", "monkey", "-p", PKG, "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(7)
    root = dump_ui()
    tap_text(root, "Start Watching")
    time.sleep(3)
    root = dismiss_dialogs(dump_ui())
    root = expand_navbar(root)
    if not tap_text(root, "Search"):
        w, h = screen_size()
        tap(int(w * 0.87), int(h * 0.905))
        time.sleep(2)
        if not find(dump_ui(), "Search movies"):
            unreachable("download-fallback", "no Search tab")
            return dump_ui()
    time.sleep(2)
    root = dump_ui()
    if not tap_text(root, "Search movies", contains=True):
        w, h = screen_size()
        tap(w // 2, int(h * 0.12))
    time.sleep(1)
    adb("shell", "input", "text", "Deadpool")
    time.sleep(5)
    root = shot("download-fallback-results")
    # Tap the first result card mentioning Deadpool below the field.
    w, h = screen_size()
    tapped = False
    if root is not None:
        for node in root.iter("node"):
            desc = (node.get("text") or "") + " " + (node.get("content-desc") or "")
            if "Deadpool" in desc:
                c = bounds_center(node.get("bounds"))
                if c and c[1] > h * 0.15:
                    tap(*c)
                    tapped = True
                    break
    if not tapped:
        unreachable("download-fallback", "no Deadpool result node")
        return dump_ui()
    time.sleep(4)
    root = shot("download-fallback-detail")
    nodes = download_nodes(root)
    if not nodes:
        unreachable("download-fallback", "no Download node on fallback detail")
        return root
    tap(*nodes[0])
    wait_download_sheet()
    return dump_ui()


def brand_new_day_step():
    """Unreleased Spider-Man: Brand New Day (2026) must show no rows."""
    try:
        adb("shell", "am", "force-stop", PKG)
        time.sleep(1)
        adb("shell", "monkey", "-p", PKG, "-c", "android.intent.category.LAUNCHER", "1")
        time.sleep(8)
        root = dismiss_dialogs(dump_ui())
        root = expand_navbar(root)
        if not tap_text(root, "Search"):
            w, h = screen_size()
            tap(int(w * 0.87), int(h * 0.905))
            time.sleep(2)
        time.sleep(2)
        root = dump_ui()
        if not tap_text(root, "Search movies", contains=True):
            w, h = screen_size()
            tap(w // 2, int(h * 0.12))
        time.sleep(1)
        adb("shell", "input", "text", "Spider-Man%sBrand%sNew%sDay")
        time.sleep(6)
        root = shot("brand-new-day-results")
        w, h = screen_size()
        tapped = False
        for node in (root.iter("node") if root is not None else []):
            desc = (node.get("text") or "") + " " + (node.get("content-desc") or "")
            if "Brand New Day" in desc:
                c = bounds_center(node.get("bounds"))
                if c and c[1] > h * 0.15:
                    tap(*c)
                    tapped = True
                    break
        if not tapped:
            unreachable("brand-new-day", "no Brand New Day result node")
            return
        time.sleep(5)
        root = shot("brand-new-day-detail")
        nodes = download_nodes(root)
        if not nodes:
            unreachable("brand-new-day", "no Download node on detail")
            return
        tap(*nodes[0])
        time.sleep(6)
        r = shot("brand-new-day-download")
        t = texts(r)
        has_rows = any("Download Quality" in x for x in t)
        no_links = any("No Downloads Found" in x or "No download" in x for x in t)
        log.append({"note": f"brand new day: select_quality={has_rows} no_links={no_links} texts={t[:20]}"})
        if tap_text(dump_ui(), "OK"):
            time.sleep(1)
    except Exception as e:
        log.append({"note": f"brand new day step error: {e}"})


def finish():
    try:
        full = adb("logcat", "-d", "-t", "3000", timeout=30).stdout
    except Exception:
        full = ""
    with open(os.path.join(OUT, "logcat.txt"), "w") as fh:
        fh.write(full)
    crash = "FATAL EXCEPTION" in full
    anr = "ANR in com.spytube.app" in full
    with open(os.path.join(OUT, "steps.json"), "w") as fh:
        json.dump({"persona": PERSONA, "crash_in_logcat": crash, "anr_in_logcat": anr, "steps": log}, fh, indent=2)
    print(f"persona {PERSONA}: {step_no} steps, crash={crash}, anr={anr}")


def main():
    adb("shell", "monkey", "-p", PKG, "-c", "android.intent.category.LAUNCHER", "1")
    if CHANGED_ONLY:
        time.sleep(0.4)
        shot("splash")
        time.sleep(1)
        shot("splash-2")
        time.sleep(6)
    else:
        time.sleep(8)
    root = shot("launch")
    if any("Welcome" in x or "Start Watching" in x for x in texts(root)):
        root = shot("welcome")
    else:
        unreachable("welcome", "welcome sheet not shown on launch")
    if any("Update" in x for x in texts(root)):
        root = shot("update-dialog")
    else:
        unreachable("update-dialog", "no update dialog on launch")
    root = dismiss_dialogs(root)
    root = shot("home")
    # Addons entry proof: labelled pill on Home opens Streaming
    # Sources with the Stremio Addons install row.
    root = tap_and_shot(root, "addons-screen", "Addons", "Stremio Addons", wait=3)
    if tap_text(root, "Back"):
        time.sleep(2)
        root = shot("home-after-addons")
    if LOADING_ONLY:
        # Shortest path to the loading card: first poster -> detail ->
        # Download tap -> Searching Downloads shot. Loading card shows
        # even for unreleased titles, so no search flow needed.
        first_poster_tap(root)
        time.sleep(4)
        root = shot("detail")
        nodes = download_nodes(root)
        if nodes:
            tap(*nodes[0])
            for _ in range(10):
                time.sleep(2)
                r = dump_ui()
                if any("Searching Downloads" in x for x in texts(r)):
                    shot("searching-downloads-dialog")
                    time.sleep(3)
                    shot("searching-downloads-dialog-2")
                    break
                if any("Download Quality" in x for x in texts(r)):
                    shot("download-quality-sheet")
                    break
            else:
                shot("after-download-tap")
        else:
            unreachable("searching-downloads-dialog", "no Download node on detail")
        finish()
        return
    if CHANGED_ONLY:
        # Released title first: unreleased hero returns no links and
        # burns the whole sheet wait.
        root = expand_navbar(root)
        if not tap_text(root, "Search"):
            w, h = screen_size()
            tap(int(w * 0.87), int(h * 0.905))
            time.sleep(2)
        time.sleep(2)
        root = dump_ui()
        if not tap_text(root, "Search movies", contains=True):
            w, h = screen_size()
            tap(w // 2, int(h * 0.12))
        time.sleep(1)
        adb("shell", "input", "text", "Deadpool")
        time.sleep(5)
        root = dump_ui()
        w, h = screen_size()
        for node in (root.iter("node") if root is not None else []):
            desc = (node.get("text") or "") + " " + (node.get("content-desc") or "")
            if "Deadpool & Wolverine" in desc:
                c = bounds_center(node.get("bounds"))
                if c and c[1] > h * 0.15:
                    tap(*c)
                    break
        time.sleep(4)
        root = shot("detail")
        root = download_sheet_step(root)
        for _ in range(3):
            swipe_down()
        root = dump_ui()
        played = tap_play_pill(root)
        if played:
            time.sleep(3)
            if foreground()[1] == "TrailerActivity":
                adb("shell", "input", "keyevent", "4")
                time.sleep(2)
                played = tap_play_pill(dump_ui())
        if played:
            root = None
            for _ in range(24):
                time.sleep(5)
                pkg, act = foreground()
                if act == "PlayerActivity":
                    root = dismiss_dialogs(dump_ui(), system_only=True)
                    break
                # Extraction runs on detail first; do not give up early.
                r = dismiss_dialogs(dump_ui(), system_only=True)
                if foreground()[1] == "PlayerActivity":
                    root = r
                    break
                t = texts(r)
                if any(x in t for x in ("Next Episode", "Speed", "Video Quality")) or ("Close" in t and "Play" not in t):
                    root = dismiss_dialogs(r, system_only=True)
                    break
            if root is None:
                shot("player-not-reached")
                log.append({"note": f"player not reached fg={foreground()} texts={texts(dump_ui())[:20]}"})
            if root is not None:
                root = shot("player")
                pw, ph = png_size(os.path.join(OUT, f"{step_no:02d}-player.png"))
                for _ in range(12):
                    r = dump_ui()
                    if find(r, "Cast", contains=True) or find(r, "Quality", contains=True):
                        break
                    tap(pw // 2, ph // 2); time.sleep(4)
                tap(pw // 2, ph // 2)
                time.sleep(1.5)
                root = shot("player-controls")
                r = dump_ui()
                if not find(r, "Cast", contains=True):
                    tap(pw // 2, ph // 2); time.sleep(1); r = dump_ui()
                if tap_text(r, "Cast", contains=True):
                    time.sleep(3)
                    root = shot("player-cast-chooser")
                    adb("shell", "input", "keyevent", "4"); time.sleep(1)
                else:
                    tap(pw // 2, ph // 2); time.sleep(1)
                    tap(int(pw * 0.883), int(ph * 0.07)); time.sleep(4)
                    root = shot("player-cast-chooser")
                    adb("shell", "input", "keyevent", "4"); time.sleep(1)
                # Player quality list (Video Quality sheet).
                r = dump_ui()
                if not find(r, "Quality", contains=True):
                    tap(pw // 2, ph // 2); time.sleep(1); r = dump_ui()
                opened = False
                for n in ("Quality", "Auto", "1080", "720"):
                    if tap_text(r, n, contains=True):
                        opened = True; break
                if not opened:
                    tap(int(pw * 0.535), int(ph * 0.91)); opened = True
                if opened:
                    time.sleep(3)
                    root = shot("player-quality-menu")
                    # Scroll once for torrent rows lower in the list.
                    adb("shell", "input", "swipe", str(pw // 2), str(int(ph * 0.8)),
                        str(pw // 2), str(int(ph * 0.3)), "300")
                    time.sleep(2)
                    root = shot("player-quality-menu-scroll")
                    adb("shell", "input", "keyevent", "4"); time.sleep(1)
                else:
                    unreachable("player-quality-menu",
                                f"no quality action in {texts(r)[:20]}")
        finish()
        return

    swipe_up()
    swipe_up()
    dismiss_dialogs(dump_ui())
    root = shot("home-scroll")

    first_poster_tap(root)
    time.sleep(4)
    root = shot("detail")
    # Trailer center inline toggle (rule 257): center auto-fades,
    # hero tap reveals it, then pause/play.
    w0, h0 = screen_size()
    tap(w0 // 2, int(h0 * 0.22)); time.sleep(1); root = dump_ui()
    root = tap_and_shot(root, "detail-trailer-pause", "Pause trailer", "Play trailer", wait=2)
    root = tap_and_shot(root, "detail-trailer-play", "Play trailer", "Pause trailer", wait=2)
    swipe_up()
    root = shot("detail-scroll")
    # Season dropdown menu (rule 259), genre chips, download dialog.
    root = tap_and_shot(root, "season-dropdown-open", "S1", "Season 1", wait=2)
    if find(root, "Seasons"):
        if not tap_text(root, "S2", "Season 2"):
            adb("shell", "input", "keyevent", "4"); time.sleep(1)
        root = shot("season-dropdown-selected")
    swipe_down()
    root = dump_ui()
    genre = None
    for g in ("Action", "Drama", "Comedy", "Science Fiction", "Thriller", "Animation"):
        if find(root, g):
            genre = g; break
    if genre:
        root = tap_and_shot(root, "detail-genre", genre, wait=1)
    else:
        unreachable("detail-genre", "no genre chip node on detail")
    root = download_sheet_step(root)
    if DOWNLOAD_ONLY:
        brand_new_day_step()
        finish()
        return

    # Scroll back to the top before tapping Play: on the scrolled
    # detail dump the hero Play pill node still exists off-screen
    # (negative bounds), so contains matching tapped empty space and
    # PlayerActivity never foregrounded in any persona (tester run
    # 49744708518, 18 of 18). At the top the pill is on-screen.
    for _ in range(3):
        swipe_down()
    root = dump_ui()
    played = tap_play_pill(root)
    if played:
        # Rule 238 guard: if the trailer still opened, back out and
        # tap the pill once more before polling for the player.
        time.sleep(3)
        if foreground()[1] == "TrailerActivity":
            adb("shell", "input", "keyevent", "4")
            time.sleep(2)
            played = tap_play_pill(dump_ui())
    if played:
        # Poll for PlayerActivity instead of sleeping a fixed 20s: stream
        # extraction takes 15-45s+ on the emulator (3 attempts, ~15s
        # timeout each; run 49737614208 logcat shows attempts at +1s/+16s),
        # and the old flow's generic dismiss tapped the player's "Close"
        # back button, finishing it before the shot. Screenshot the
        # extracting state as soon as the player is foreground, then wait
        # for controls (Next/Speed) up to 70s more. Entering fullscreen
        # raises the system "Viewing full screen" dialog (GOT IT), so
        # system_only dismiss runs, never the generic label list.
        root = None
        for _ in range(15):
            time.sleep(5)
            pkg, act = foreground()
            if act == "PlayerActivity":
                root = dismiss_dialogs(dump_ui(), system_only=True)
                break
            if act == "DetailActivity":
                log.append({"note": "player finished before foreground detected"})
                break
            if not act:
                # Foreground parse can still miss on some API levels
                # (rule 207): player-only hierarchy texts are foreground
                # evidence on their own.
                r = dump_ui()
                t = texts(r)
                if any(x in t for x in ("Next Episode", "Speed")) or \
                        ("Close" in t and "Play" not in t):
                    root = dismiss_dialogs(r, system_only=True)
                    break
        if root is not None:
            root = shot("player")
            for _ in range(14):
                time.sleep(5)
                r = dump_ui()
                t = texts(r)
                root = r
                if any(x in t for x in ("Next", "Next Episode")) or find(r, "Speed", contains=True):
                    break
                act2 = foreground()[1]
                if act2 and act2 != "PlayerActivity":
                    log.append({"note": "player left foreground while waiting for controls"})
                    break
            # Center tap must use the captured frame's orientation: the
            # player is landscape, wm size reports portrait.
            pw, ph = png_size(os.path.join(OUT, f"{step_no:02d}-player.png"))
            tap(pw // 2, ph // 2)
            time.sleep(1.5)
            root = shot("player-controls")
            # Cast chooser: tap the route button (content-desc
            # contains "Cast"), capture picker or permission ask.
            r = dump_ui()
            if not find(r, "Cast", contains=True):
                tap(pw // 2, ph // 2); time.sleep(1); r = dump_ui()
            if tap_text(r, "Cast", contains=True):
                time.sleep(3)
                root = shot("player-cast-chooser")
                adb("shell", "input", "keyevent", "4"); time.sleep(1)
            else:
                unreachable("player-cast-chooser",
                            f"no Cast button in {texts(r)[:20]}")
            for menu_name, needles in (
                    ("player-speed-menu", ("Speed",)),
                    ("player-quality-menu", ("Quality", "Auto", "1080", "720")),
                    ("player-audio-subtitles-menu", ("Audio",)),
                    ("player-episodes-menu", ("Episodes",))):
                r = dump_ui()
                # Controls auto-hide; center tap reveals.
                if not find(r, needles[0], contains=True):
                    tap(pw // 2, ph // 2); time.sleep(1); r = dump_ui()
                opened = False
                for n in needles:
                    if tap_text(r, n, contains=True):
                        opened = True; break
                if opened:
                    time.sleep(2)
                    root = shot(menu_name)
                    adb("shell", "input", "keyevent", "4"); time.sleep(1)
                else:
                    unreachable(menu_name, f"no bottom action {needles} in {texts(r)[:20]}")
            root = dump_ui()
            if tap_text(root, "Next", contains=True):
                time.sleep(10)
                root = shot("next-episode")
            adb("shell", "input", "keyevent", "4")
            time.sleep(2)
            root = shot("back-from-player")
        else:
            log.append({"note": "PlayerActivity never foregrounded after Play tap"})
    else:
        log.append({"note": "Play button not found on detail"})

    adb("shell", "input", "keyevent", "4")
    time.sleep(2)
    ensure_app()
    root = shot("home-again")
    root = dismiss_dialogs(root)

    # Long-press a poster: iOS context menu. Make sure we are on Home first;
    # the player flow can leave us in the player or on detail.
    for _ in range(3):
        root = dump_ui()
        if find(root, "Top 10", contains=True) or find(root, "Trending", contains=True):
            break
        adb("shell", "input", "keyevent", "4")
        time.sleep(2)
    root = shot("pre-context-menu")
    w, h = screen_size()
    # Scroll until a rail poster ("Number N:") is in the dump. At hero
    # position the first large clickable is the pager, which owns no
    # long-press menu; 11 of 15 personas failed that way in run
    # 50025550440 while the app menu itself works (zh proof).
    ctx_target = None
    for _scroll in range(4):
        if root is not None:
            for node in root.iter("node"):
                desc = (node.get("text") or "") + " " + (node.get("content-desc") or "")
                if "Number 1:" in desc or "Number 2:" in desc:
                    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds") or "")
                    if m:
                        x1, y1, x2, y2 = map(int, m.groups())
                        if y2 < h * 0.88:
                            ctx_target = ((x1 + x2) // 2, (y1 + y2) // 2)
                    break
        if ctx_target:
            break
        adb("shell", "input", "swipe", str(w // 2), str(int(h * 0.65)), str(w // 2), str(int(h * 0.35)), "400")
        time.sleep(1)
        root = dump_ui()
    # Long-press a real poster card from the UI dump. Prefer the Top 10
    # "Number 1:" card (its combinedClickable owns the long-press menu);
    # fixed fractions landed in gaps, and the old first-match swipe-900
    # registered as a click and navigated to detail in runs 49731160191
    # and 49737614208 (poster-context-menu shot was a detail page).
    # draganddrop holds the press properly; verify the menu by its
    # "Details" row, back out and retry once if the press clicked through.
    target = ctx_target
    if target is None and root is not None:
        fallback = None
        for node in root.iter("node"):
            if node.get("clickable") != "true":
                continue
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds") or "")
            if not m:
                continue
            x1, y1, x2, y2 = map(int, m.groups())
            if not ((x2 - x1) > w * 0.2 and (y2 - y1) > h * 0.08 and h * 0.15 < y1 and y2 < h * 0.88):
                continue
            center = ((x1 + x2) // 2, (y1 + y2) // 2)
            desc = (node.get("text") or "") + " " + (node.get("content-desc") or "")
            if "Number 1:" in desc:
                target = center
                break
            if fallback is None:
                fallback = center
        target = target or fallback
    tx, ty = target or (w // 6, int(h * 0.5))
    menu_open = False
    for attempt in range(2):
        if attempt == 0:
            adb("shell", "input", "draganddrop", str(tx), str(ty), str(tx), str(ty), "1500")
        else:
            adb("shell", "input", "swipe", str(tx), str(ty), str(tx), str(ty), "1500")
        time.sleep(2)
        r = dump_ui()
        if find(r, "Details"):
            menu_open = True
            root = r
            break
        if foreground()[1] == "DetailActivity":
            # Press registered as a click; return home and retry.
            adb("shell", "input", "keyevent", "4")
            time.sleep(2)
            root = dump_ui()
        else:
            root = r
    if not menu_open:
        log.append({"note": "poster context menu not opened after long-press retries"})
    root = shot("poster-context-menu")
    adb("shell", "input", "keyevent", "4")
    time.sleep(1)

    root = expand_navbar(root)
    if tap_text(root, "Search"):
        time.sleep(2)
        root = shot("search")
        adb("shell", "input", "text", "avengers")
        time.sleep(4)
        root = shot("search-results")
        # One back closes the keyboard; a second back exits the app
        # when search already closed. Back again only if the dump
        # still shows the search screen (rule 223).
        adb("shell", "input", "keyevent", "4")
        time.sleep(1)
        r = dump_ui()
        if any("Search movies" in x for x in texts(r)):
            adb("shell", "input", "keyevent", "4")
            time.sleep(1)

    wait_for_app()
    root = expand_navbar(dump_ui())
    if tap_text(root, "Home"):
        time.sleep(2); root = dump_ui()
    root = tap_and_shot(root, "see-all", "See All", contains=True, wait=3)
    if foreground()[1] == "SeeAllActivity":
        adb("shell", "input", "keyevent", "4"); time.sleep(1)
    root = dump_ui()
    if find(root, "My List", contains=True):
        root = tap_and_shot(root, "my-list", "My List", contains=True, wait=2)
        adb("shell", "input", "keyevent", "4"); time.sleep(1)
    else:
        unreachable("my-list", "no My List node on home; check Offline tab shot")
    root = shot("pre-tabs")
    for tab in ("Movies", "Live TV", "Offline", "Home"):
        # Exact content description only, after expanding the minimized
        # pill. Contains matching taps section headers like Top 10
        # Movies and the tab never switches (run 49383289479).
        root = expand_navbar(root)
        tapped = tap_text(root, tab)
        if not tapped:
            # Retry once after re-polling for the app before logging
            # the tab missing (rule 213): a dump raced during relaunch
            # is a driver race, never an app defect.
            root = wait_for_app() or root
            root = expand_navbar(root)
            tapped = tap_text(root, tab)
        if tapped:
            time.sleep(3)
            root = shot("tab-" + tab.lower().replace(" ", "-"))
            if tab == "Live TV":
                time.sleep(8)
                root = shot("tab-live-tv-loaded")
        else:
            log.append({"note": f"tab {tab} not found after expand"})

    finish()


if __name__ == "__main__":
    main()
