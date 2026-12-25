#!/usr/bin/env python3
import os, re, shlex, subprocess, sys, time, xml.etree.ElementTree as ET

OUT = sys.argv[1] if len(sys.argv) > 1 else "results/player-proof"
os.makedirs(OUT, exist_ok=True)
LOG = []

def sh(*args, timeout=90):
    r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr

def adb(*args, timeout=90):
    return sh("adb", *args, timeout=timeout)

def shot(name):
    adb("shell", "screencap", "-p", "/sdcard/shot.png")
    adb("pull", "/sdcard/shot.png", os.path.join(OUT, name + ".png"))
    LOG.append("shot " + name)
    print("shot", name, flush=True)

def dump():
    adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
    adb("pull", "/sdcard/ui.xml", os.path.join(OUT, "ui.xml"))
    try:
        return ET.parse(os.path.join(OUT, "ui.xml")).getroot()
    except Exception as e:
        print("dump fail", e); return None

def nodes(root):
    out = []
    if root is None: return out
    for n in root.iter("node"):
        t = (n.get("text") or "").strip()
        d = (n.get("content-desc") or "").strip()
        b = n.get("bounds") or ""
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b)
        if m:
            x = (int(m.group(1)) + int(m.group(3))) // 2
            y = (int(m.group(2)) + int(m.group(4))) // 2
            out.append((t, d, x, y, b))
    return out

def tap(x, y, wait=1.0):
    adb("shell", "input", "tap", str(x), str(y))
    time.sleep(wait)

def tap_text(root, needle, wait=1.0):
    for t, d, x, y, b in nodes(root):
        if needle.lower() in t.lower() or needle.lower() in d.lower():
            print("tap", needle, "->", t, d, x, y, flush=True)
            tap(x, y, wait)
            return True
    print("not found", needle, flush=True)
    return False

def texts(root):
    return [t for t, d, x, y, b in nodes(root) if t]

def launch(title, tmdb, is_tv=False, season=1, episode=1, sheet=None):
    adb("shell", "am", "force-stop", "com.spytube.app")
    time.sleep(1)
    cmd = "am start -n com.spytube.app/.PlayerActivity --es title " + shlex.quote(title) + " --es tmdbId " + str(tmdb)
    if is_tv:
        cmd += f" --ez isTv true --ei season {season} --ei episode {episode}"
    if sheet:
        cmd += " --es initialSheet " + sheet
    print(adb("shell", cmd), flush=True)
    time.sleep(3)
    dismiss()

def dismiss():
    for _ in range(4):
        root = dump()
        ts = texts(root)
        if any("GOT IT" in t for t in ts):
            tap_text(root, "GOT IT", 1.5); continue
        if any("ALLOW" in t.upper() for t in ts) and any(k in " ".join(ts).lower() for k in ["location", "nearby", "devices"]):
            tap_text(root, "DON", 1.5); continue
        break

def wait_playing(name, seconds=75):
    # Poll screenshots; advancing proof = two frames seconds apart + UI time text if present.
    start = time.time()
    shot(name + "-a")
    while time.time() - start < seconds:
        time.sleep(10)
        dismiss()
        root = dump()
        ts = texts(root)
        print(name, "texts:", ts[:20], flush=True)
        if any("couldn't" in t.lower() or "no sources" in t.lower() or "failed" in t.lower() for t in ts):
            shot(name + "-error")
            return False
    shot(name + "-b")
    return True

def open_quality():
    root = dump()
    # tap centre to reveal controls
    tap(1200, 540, 1.5)
    root = dump()
    print("controls texts:", texts(root)[:30], flush=True)
    if tap_text(root, "Quality", 2) or tap_text(root, "1080", 2) or tap_text(root, "Auto", 2):
        return dump()
    return root

def provider_row(root, provider):
    # chip text node = provider; tap same row y at x of chip
    for t, d, x, y, b in nodes(root):
        if t.strip().lower() == provider.lower():
            print("provider row", provider, x, y, flush=True)
            tap(x, y, 2)
            return True
    return False

def main():
    print(adb("root"), flush=True)
    time.sleep(2)
    print(adb("install", "-r", "app-release.apk", timeout=180), flush=True)
    adb("logcat", "-c")
    for perm in ["android.permission.POST_NOTIFICATIONS","android.permission.BLUETOOTH_CONNECT","android.permission.NEARBY_WIFI_DEVICES"]:
        print(adb("shell", "pm", "grant", "com.spytube.app", perm), flush=True)

    # Title 1: Deadpool & Wolverine (movie), provider rows via initialSheet
    launch("Deadpool & Wolverine", 533535)
    wait_playing("deadpool-auto", 45)
    launch("Deadpool & Wolverine", 533535, sheet="quality")
    time.sleep(25); dismiss(); shot("deadpool-quality")
    root = dump(); print("quality texts:", texts(root), flush=True)
    for prov in ["4KHDHub", "HDHub4U", "NxSha", "MovieBox", "Torrent"]:
        launch("Deadpool & Wolverine", 533535, sheet="quality")
        time.sleep(25); dismiss()
        root = dump()
        found = provider_row(root, prov)
        if not found:
            for _ in range(4):
                adb("shell", "input", "swipe", "1200", "800", "1200", "350", "300")
                time.sleep(1); root = dump()
                if provider_row(root, prov):
                    found = True; break
        if found:
            wait_playing("deadpool-" + prov.lower(), 40)
        else:
            print("provider absent", prov, "texts:", texts(root), flush=True)
            shot("deadpool-absent-" + prov.lower())
    launch("Deadpool & Wolverine", 533535, sheet="audio")
    time.sleep(25); dismiss(); shot("deadpool-audio")
    print("audio texts:", texts(dump()), flush=True)

    # Title 2: Dune Part Two
    launch("Dune: Part Two", 693134)
    wait_playing("dune-auto", 60)
    root = open_quality()
    shot("dune-quality")
    print("dune quality texts:", texts(root), flush=True)

    # Title 3: Wednesday S1E1
    launch("Wednesday", 119051, is_tv=True, season=1, episode=1)
    wait_playing("wednesday-auto", 60)
    root = open_quality()
    shot("wednesday-quality")
    print("wednesday quality texts:", texts(root), flush=True)

    with open(os.path.join(OUT, "logcat.txt"), "w") as f:
        f.write(adb("logcat", "-d", timeout=120))
    with open(os.path.join(OUT, "steps.txt"), "w") as f:
        f.write("\n".join(LOG))
    print("done", flush=True)

if __name__ == "__main__":
    main()
