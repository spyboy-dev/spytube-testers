#!/usr/bin/env python3
"""SPYTube persona explorer v2: drives adb through the main flows,
screenshotting every step and dumping the UI hierarchy.

Usage: explore.py <outdir> <persona-name>
"""
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

OUT = sys.argv[1]
PERSONA = sys.argv[2]
PKG = "com.spytube.app"
os.makedirs(OUT, exist_ok=True)
log = []
step_no = 0


def sh(*args, timeout=60):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def adb(*args, timeout=60):
    return sh("adb", *args, timeout=timeout)


def foreground_pkg():
    out = adb("shell", "dumpsys", "window", "windows").stdout
    m = re.search(r"mCurrentFocus=Window\{[^}]*\s(\S+)/", out)
    if m:
        return m.group(1)
    m = re.search(r"mFocusedApp=ActivityRecord\{[^}]*\s(\S+)/", out)
    return m.group(1) if m else ""


def ensure_app():
    if foreground_pkg() != PKG:
        adb("shell", "monkey", "-p", PKG, "-c", "android.intent.category.LAUNCHER", "1")
        time.sleep(4)


def shot(name):
    global step_no
    step_no += 1
    path = os.path.join(OUT, f"{step_no:02d}-{name}.png")
    with open(path, "wb") as fh:
        fh.write(subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True, timeout=30).stdout)
    dump = dump_ui()
    log.append({"step": step_no, "name": name, "shot": os.path.basename(path),
                "fg": foreground_pkg(), "texts": texts(dump)[:40]})
    return dump


def dump_ui():
    adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
    out = adb("exec-out", "cat", "/sdcard/ui.xml").stdout
    try:
        return ET.fromstring(out)
    except Exception:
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


def screen_size():
    out = adb("shell", "wm", "size").stdout
    m = re.search(r"(\d+)x(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)


def swipe_up():
    w, h = screen_size()
    adb("shell", "input", "swipe", str(w // 2), str(int(h * 0.75)), str(w // 2), str(int(h * 0.3)), "300")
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
            if x1 < w * 0.2 and y1 > h * 0.75 and (x2 - x1) < w * 0.3 and (y2 - y1) < h * 0.1:
                tap((x1 + x2) // 2, (y1 + y2) // 2)
                time.sleep(1.5)
                root = dump_ui()
                if find(root, "Movies") or find(root, "Offline"):
                    return root
                break
    for _ in range(3):
        adb("shell", "input", "swipe", str(w // 2), str(int(h * 0.35)),
            str(w // 2), str(int(h * 0.8)), "300")
        time.sleep(1.2)
        root = dump_ui()
        if find(root, "Movies") or find(root, "Offline"):
            break
    return root


def dismiss_dialogs(root):
    # Loop: a system ANR dialog ("Wait") can sit over the app welcome
    # sheet ("Start Watching"), so one tap is not enough. Run
    # 49276483691 lost home-scroll/detail/context-menu shots to that.
    for _ in range(6):
        tapped = False
        for label in ("Wait", "Start Watching", "GOT IT", "Got it", "OK", "Later", "Skip", "Close", "Dismiss"):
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


def main():
    adb("shell", "monkey", "-p", PKG, "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(8)
    root = shot("launch")
    root = dismiss_dialogs(root)
    root = shot("home")

    swipe_up()
    swipe_up()
    dismiss_dialogs(dump_ui())
    root = shot("home-scroll")

    first_poster_tap(root)
    time.sleep(4)
    root = shot("detail")
    swipe_up()
    root = shot("detail-scroll")

    played = tap_text(root, "Play", contains=True)
    if played:
        time.sleep(20)
        root = shot("player")
        w, h = screen_size()
        tap(w // 2, h // 2)
        root = shot("player-controls")
        if tap_text(root, "Next", contains=True):
            time.sleep(10)
            root = shot("next-episode")
        adb("shell", "input", "keyevent", "4")
        time.sleep(2)
        root = shot("back-from-player")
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
    # Long-press the center of a real poster card from the UI dump.
    # Fixed fractions landed in the gap between posters (w//3, 0.72h),
    # so the context menu never opened and the shot matched pre-menu.
    target = None
    if root is not None:
        for node in root.iter("node"):
            if node.get("clickable") != "true":
                continue
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds") or "")
            if not m:
                continue
            x1, y1, x2, y2 = map(int, m.groups())
            if (x2 - x1) > w * 0.2 and (y2 - y1) > h * 0.08 and h * 0.15 < y1 and y2 < h * 0.88:
                target = ((x1 + x2) // 2, (y1 + y2) // 2)
                break
    tx, ty = target or (w // 6, int(h * 0.5))
    adb("shell", "input", "swipe", str(tx), str(ty), str(tx), str(ty), "900")
    time.sleep(2)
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
        adb("shell", "input", "keyevent", "4")
        time.sleep(1)
        adb("shell", "input", "keyevent", "4")

    ensure_app()
    root = shot("pre-tabs")
    for tab in ("Movies", "Live TV", "Offline", "Home"):
        # A crash on one tab must not blind the rest: relaunch first.
        # Run 49392623209 native-crashed on Movies and every later tab
        # reported not found against the launcher.
        ensure_app()
        # Exact content description only, after expanding the minimized
        # pill. Contains matching taps section headers like Top 10
        # Movies and the tab never switches (run 49383289479).
        root = expand_navbar(root)
        if tap_text(root, tab):
            time.sleep(3)
            root = shot("tab-" + tab.lower().replace(" ", "-"))
            if tab == "Live TV":
                time.sleep(8)
                root = shot("tab-live-tv-loaded")
        else:
            log.append({"note": f"tab {tab} not found after expand"})

    full = adb("logcat", "-d", timeout=120).stdout
    with open(os.path.join(OUT, "logcat.txt"), "w") as fh:
        fh.write(full)
    # Native crashes (SIGSEGV in RenderThread) carry no FATAL EXCEPTION;
    # run 49392623209 reported crash=0 while all 17 personas died on
    # tab switch. Count both.
    crash = "FATAL EXCEPTION" in full or "Fatal signal" in full
    anr = "ANR in com.spytube.app" in full
    with open(os.path.join(OUT, "steps.json"), "w") as fh:
        json.dump({"persona": PERSONA, "crash_in_logcat": crash, "anr_in_logcat": anr, "steps": log}, fh, indent=2)
    print(f"persona {PERSONA}: {step_no} steps, crash={crash}, anr={anr}")


if __name__ == "__main__":
    main()
