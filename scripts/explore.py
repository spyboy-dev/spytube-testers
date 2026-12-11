#!/usr/bin/env python3
"""SPYTube persona explorer: drives adb through the main flows,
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


def shot(name):
    global step_no
    step_no += 1
    path = os.path.join(OUT, f"{step_no:02d}-{name}.png")
    with open(path, "wb") as fh:
        fh.write(subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True, timeout=30).stdout)
    dump = dump_ui()
    log.append({"step": step_no, "name": name, "shot": os.path.basename(path), "texts": texts(dump)[:40]})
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
        t = (node.get("text") or "").strip()
        d = (node.get("content-desc") or "").strip()
        for v in (t, d):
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


def swipe_up():
    size = adb("shell", "wm", "size").stdout
    m = re.search(r"(\d+)x(\d+)", size)
    w, h = (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)
    adb("shell", "input", "swipe", str(w // 2), str(int(h * 0.75)), str(w // 2), str(int(h * 0.3)), "300")
    time.sleep(1.0)


def main():
    adb("shell", "monkey", "-p", PKG, "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(6)
    root = shot("launch")
    # Dismiss any welcome/update dialog buttons if present
    for label in ("OK", "Got it", "Later", "Skip", "Close", "Dismiss"):
        if tap_text(root, label):
            root = shot("after-dialog")
            break

    swipe_up()
    root = shot("home-scroll")

    # Open first poster: tap center of screen content area
    size = adb("shell", "wm", "size").stdout
    m = re.search(r"(\d+)x(\d+)", size)
    w, h = (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)
    tap(int(w * 0.25), int(h * 0.35))
    time.sleep(3)
    root = shot("detail")

    played = tap_text(root, "Play", contains=True)
    if played:
        time.sleep(8)
        root = shot("player")
        tap(w // 2, h // 2)  # show controls
        root = shot("player-controls")
        if tap_text(root, "Next Episode", contains=True):
            time.sleep(6)
            root = shot("next-episode")
        adb("shell", "input", "keyevent", "4")
        time.sleep(2)
        root = shot("back-from-player")
    else:
        log.append({"note": "Play button not found on detail"})

    adb("shell", "input", "keyevent", "4")
    time.sleep(2)
    root = shot("home-again")

    if tap_text(root, "Search", contains=True):
        time.sleep(2)
        root = shot("search")
        adb("shell", "input", "text", "avengers")
        time.sleep(3)
        root = shot("search-results")
        adb("shell", "input", "keyevent", "4")

    root = shot("pre-tabs")
    for tab in ("Movies", "Live TV", "Downloads", "My List", "Home"):
        if tap_text(root, tab, contains=True):
            time.sleep(2.5)
            root = shot("tab-" + tab.lower().replace(" ", "-"))

    adb("logcat", "-d", "-t", "300")
    with open(os.path.join(OUT, "logcat.txt"), "w") as fh:
        fh.write(adb("logcat", "-d", "-t", "400").stdout)
    crash = "FATAL EXCEPTION" in open(os.path.join(OUT, "logcat.txt")).read()
    with open(os.path.join(OUT, "steps.json"), "w") as fh:
        json.dump({"persona": PERSONA, "crash_in_logcat": crash, "steps": log}, fh, indent=2)
    print(f"persona {PERSONA}: {step_no} steps, crash={crash}")


if __name__ == "__main__":
    main()
