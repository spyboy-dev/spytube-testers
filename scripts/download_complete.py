#!/usr/bin/env python3
"""SPYTube download completion tester.

Opens Deadpool & Wolverine, opens the Download Quality sheet, scans the
inline-chip rows, taps the row body of the smallest practical Hindi row
(MovieBox 360/480 preferred, else smallest Hindi non-torrent), then polls
the app download dir + logcat + Offline UI until the download is proven
COMPLETED (final file > 0 bytes, no .temp, completion log / Offline
completed state) or an exact failure reason is recorded.

Usage: download_complete.py <outdir>
Env: DOWNLOAD_TIMEOUT_SEC (default 2700), DOWNLOAD_STALL_SEC (default 420)
Exit 0 only on proven completion.
"""
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

OUT = sys.argv[1] if len(sys.argv) > 1 else "results/download-complete"
PKG = "com.spytube.app"
TIMEOUT = int(os.environ.get("DOWNLOAD_TIMEOUT_SEC", "2700"))
STALL = int(os.environ.get("DOWNLOAD_STALL_SEC", "420"))
os.makedirs(OUT, exist_ok=True)

result = {
    "status": "running",
    "title": "Deadpool & Wolverine",
    "rows_seen": [],
    "chosen_row": None,
    "tap": None,
    "progress": [],
    "completion_proof": None,
    "failure_reason": None,
    "steps": [],
    "app_version": None,
}
step_no = 0


def save():
    with open(os.path.join(OUT, "results.json"), "w") as fh:
        json.dump(result, fh, indent=2)


def adb(*args, timeout=60):
    return subprocess.run(["adb", *args], capture_output=True, text=True,
                          timeout=timeout)


def screen_size():
    out = adb("shell", "wm", "size").stdout
    m = re.search(r"(\d+)x(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)


def dump_ui():
    """Fresh hierarchy dump. The old explorer never deleted ui.xml, so a
    failed dump silently re-read the previous screen (run 52257115193
    filed home texts under the sheet screenshot). Delete first, retry."""
    for _ in range(4):
        adb("shell", "rm", "-f", "/sdcard/ui.xml")
        adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
        out = adb("exec-out", "cat", "/sdcard/ui.xml").stdout
        try:
            return ET.fromstring(out)
        except Exception:
            time.sleep(2)
    return None


def nodes(root):
    out = []
    if root is None:
        return out
    for node in root.iter("node"):
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]",
                     node.get("bounds") or "")
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        out.append({
            "text": (node.get("text") or "").strip(),
            "desc": (node.get("content-desc") or "").strip(),
            "bounds": [x1, y1, x2, y2],
            "cx": (x1 + x2) // 2, "cy": (y1 + y2) // 2,
            "clickable": node.get("clickable") == "true",
        })
    return out


def texts(root):
    seen = []
    for n in nodes(root):
        for v in (n["text"], n["desc"]):
            if v and v not in seen:
                seen.append(v)
    return seen


def shot(name):
    global step_no
    step_no += 1
    path = os.path.join(OUT, f"{step_no:02d}-{name}.png")
    for _ in range(3):
        try:
            with open(path, "wb") as fh:
                fh.write(subprocess.run(
                    ["adb", "exec-out", "screencap", "-p"],
                    capture_output=True, timeout=30).stdout)
        except Exception:
            pass
        if os.path.exists(path) and os.path.getsize(path) < 20000:
            try:
                adb("shell", "screencap", "-p", "/sdcard/shot.png")
                adb("pull", "/sdcard/shot.png", path)
            except Exception:
                pass
        if os.path.exists(path) and os.path.getsize(path) >= 20000:
            break
        time.sleep(2)
    root = dump_ui()
    result["steps"].append({"step": step_no, "name": name,
                             "shot": os.path.basename(path),
                             "texts": texts(root)[:40]})
    save()
    print(f"[{step_no}] {name}: {texts(root)[:8]}", flush=True)
    return root


def tap(x, y, wait=1.2):
    adb("shell", "input", "tap", str(int(x)), str(int(y)))
    time.sleep(wait)


def find(root, needle, contains=False):
    for n in nodes(root):
        t = (n["text"] + " " + n["desc"]).strip()
        if (needle.lower() in t.lower()) if contains else \
                (t.lower() == needle.lower()):
            return n
    return None


def tap_text(root, needle, contains=False):
    n = find(root, needle, contains)
    if n:
        tap(n["cx"], n["cy"])
        return True
    return False


def swipe(x, y1, y2, ms=350):
    adb("shell", "input", "swipe", str(int(x)), str(int(y1)),
        str(int(x)), str(int(y2)), str(ms))
    time.sleep(1.4)


def dismiss_dialogs(root):
    for _ in range(6):
        tapped = False
        for label in ("Wait", "Start Watching", "GOT IT", "Got it", "OK",
                      "Later", "Skip", "Dismiss"):
            if tap_text(root, label, contains=(label == "Start Watching")):
                time.sleep(1.5)
                root = dump_ui()
                tapped = True
                break
        if not tapped:
            break
    return root


def expand_navbar(root):
    if find(root, "Search") or find(root, "Offline"):
        return root
    w, h = screen_size()
    for n in nodes(root):
        if not n["clickable"]:
            continue
        x1, y1, x2, y2 = n["bounds"]
        centered = w * 0.3 < x1 and x2 < w * 0.7
        if (x1 < w * 0.2 or centered) and y1 > h * 0.75 and \
                (x2 - x1) < w * 0.35 and (y2 - y1) < h * 0.1:
            tap(n["cx"], n["cy"], wait=1.5)
            root = dump_ui()
            if find(root, "Search") or find(root, "Offline"):
                return root
            break
    for _ in range(3):
        swipe(w // 2, h * 0.5, h * 0.85, 300)
        root = dump_ui()
        if any(t in texts(root) for t in ("Flashlight", "Bluetooth")):
            adb("shell", "input", "keyevent", "4")
            time.sleep(1.5)
            root = dump_ui()
        if find(root, "Search") or find(root, "Offline"):
            break
    return root


# ---------------------------------------------------------------- rows

PROVIDERS = ("MovieBox", "NxSha", "4KHDHub", "HDHub4U", "Dramachi",
             "Stremio", "Torrent")
TITLE_RE = re.compile(
    r"^(2160p|1440p|1080p|720p|576p|480p|360p|240p|4K|8K|UHD|FHD|HD|SD|Auto)\b"
    r"(?:\s*\(4K\))?\s*(?:[•\-·]\s*(.+))?$", re.I)
SIZE_RE = re.compile(r"([\d]+(?:[.,][\d]+)?)\s*(GB|MB|KB|GiB|MiB)\b", re.I)
QUALITY_RANK = {"240p": 240, "360p": 360, "480p": 480, "576p": 576,
                "720p": 720, "1080p": 1080, "1440p": 1440,
                "2160p": 2160, "4k": 2160, "8k": 4320, "uhd": 2160,
                "fhd": 1080, "hd": 720, "sd": 480, "auto": 720}


def parse_size_bytes(text):
    m = SIZE_RE.search(text or "")
    if not m:
        return 0
    value = float(m.group(1).replace(",", "."))
    unit = m.group(2).upper()
    mult = {"KB": 10**3, "MB": 10**6, "GB": 10**9,
            "MIB": 1024**2, "GIB": 1024**3}[unit]
    return int(value * mult)


def parse_rows(root):
    """Group sheet rows from one dump: title node (quality • size),
    subtitle node just below it, provider chip on the same row band."""
    ns = [n for n in nodes(root) if n["text"]]
    rows = []
    for n in ns:
        m = TITLE_RE.match(n["text"])
        if not m or "Download" in n["text"]:
            continue
        quality = m.group(1)
        size_text = (m.group(2) or "").strip()
        # Subtitle: nearest text node below the title, left-aligned-ish,
        # within one row height, not another title/chip.
        subtitle, sub_cy = "", None
        for s in ns:
            if s is n or TITLE_RE.match(s["text"]):
                continue
            if s["text"] in PROVIDERS:
                continue
            dy = s["cy"] - n["cy"]
            if not any(c.isalpha() for c in s["text"]):
                continue
            if 10 < dy < 110 and abs(s["bounds"][0] - n["bounds"][0]) < 80:
                if sub_cy is None or dy < sub_cy - n["cy"]:
                    subtitle, sub_cy = s["text"], s["cy"]
        # Chip: provider text whose band overlaps title..subtitle.
        chip = ""
        band_lo, band_hi = n["bounds"][1] - 15, (sub_cy or n["cy"]) + 40
        for s in ns:
            if s["text"] in PROVIDERS and band_lo <= s["cy"] <= band_hi:
                chip = s["text"]
                break
        if not chip and not subtitle:
            continue  # detail-screen badge (e.g. "4K"), not a sheet row
        rows.append({
            "title": n["text"], "quality": quality,
            "quality_rank": QUALITY_RANK.get(quality.lower(), 0),
            "size_text": size_text,
            "size_bytes": parse_size_bytes(n["text"]),
            "subtitle": subtitle, "provider": chip,
            "hindi": "hindi" in subtitle.lower(),
            "title_cx": n["cx"], "title_cy": n["cy"],
            "row_cy": (n["cy"] + sub_cy) // 2 if sub_cy else n["cy"],
            "bounds": n["bounds"],
        })
    return sorted(rows, key=lambda r: r["title_cy"])


def row_key(r):
    return (r["title"], r["subtitle"], r["provider"])


def choose_row(rows):
    hindi = [r for r in rows if r["hindi"]
             and "torrent" not in r["provider"].lower()]
    pool = hindi or [r for r in rows
                     if "torrent" not in r["provider"].lower()]
    if not pool:
        return None, "no non-torrent rows in sheet"
    moviebox_low = [r for r in pool if r["provider"] == "MovieBox"
                    and r["quality_rank"] in (360, 480)]
    if moviebox_low:
        chosen = min(moviebox_low,
                     key=lambda r: (r["size_bytes"] or 10**15,
                                    r["quality_rank"]))
        return chosen, "MovieBox 360/480 Hindi preferred"
    sized = [r for r in pool if r["size_bytes"] > 0]
    if sized:
        chosen = min(sized, key=lambda r: r["size_bytes"])
        return chosen, ("smallest Hindi non-torrent by size" if hindi
                        else "no Hindi rows; smallest non-torrent by size")
    chosen = min(pool, key=lambda r: r["quality_rank"])
    return chosen, "no sizes parsed; lowest quality Hindi non-torrent"


def candidate_rows(rows):
    """Practical Hindi candidates in try order: MovieBox 360/480 first,
    then smallest Hindi non-torrent. Streaming-only rows (Auto/HLS) and
    rows without a parsed size/provider are not practical downloads."""
    pool, seen = [], set()
    for r in rows:
        k = row_key(r)
        if k in seen or not r["hindi"] or not r["provider"]:
            continue
        if "torrent" in r["provider"].lower() or r["size_bytes"] <= 0:
            continue
        if "hls" in r["title"].lower() or r["quality"].lower() == "auto":
            continue
        seen.add(k)
        pool.append(r)
    moviebox_low = sorted(
        [r for r in pool if r["provider"] == "MovieBox"
         and r["quality_rank"] in (360, 480)],
        key=lambda r: r["size_bytes"])
    rest = sorted([r for r in pool if r not in moviebox_low],
                  key=lambda r: r["size_bytes"])
    return moviebox_low + rest


# ---------------------------------------------------------------- proof

DOWNLOAD_DIRS = [
    "/sdcard/Android/data/com.spytube.app/files/Download",
    "/sdcard/Android/data/com.spytube.app/files/Downloads",
    "/sdcard/Download",
]


def download_files():
    files = {}
    for d in DOWNLOAD_DIRS:
        out = adb("shell", "ls", "-l", d).stdout
        for line in out.splitlines():
            m = re.match(r"^-.*?\s(\d+)\s+\d{4}-\d{2}-\d{2}\s+"
                         r"\d{2}:\d{2}\s+(.+)$", line.strip())
            if m:
                files[f"{d}/{m.group(2).strip()}"] = int(m.group(1))
    return files


def logcat_tail(lines=4000):
    try:
        return adb("logcat", "-d", "-t", str(lines), timeout=30).stdout
    except Exception:
        return ""


def download_log_lines():
    keep = []
    for line in logcat_tail().splitlines():
        if any(k in line for k in ("HiCineDownload", "Download completed",
                                   "Download error", "Download enqueued",
                                   "Download failed", "Download search")):
            keep.append(line.strip())
    return keep


def fail(reason):
    result["status"] = "failed"
    result["failure_reason"] = reason
    print("FAIL:", reason, flush=True)
    finish()
    return 1


def finish():
    full = logcat_tail(6000)
    with open(os.path.join(OUT, "logcat.txt"), "w") as fh:
        fh.write(full)
    with open(os.path.join(OUT, "download-log.txt"), "w") as fh:
        fh.write("\n".join(download_log_lines()) + "\n")
    result["crash_in_logcat"] = "FATAL EXCEPTION" in full
    save()
    print(json.dumps({k: result[k] for k in
                      ("status", "chosen_row", "failure_reason",
                       "completion_proof")}, indent=2), flush=True)


# ---------------------------------------------------------------- flow

def open_deadpool_detail():
    adb("shell", "monkey", "-p", PKG,
        "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(8)
    root = shot("launch")
    root = dismiss_dialogs(root)
    # Emulator DNS can lag boot (run 52263496629: home/search both
    # "Couldn't load", NetworkMonitor UnknownHost at start). Retry
    # until content loads instead of failing on a cold network.
    for _ in range(15):
        if not any("Couldn't load" in x for x in texts(root)):
            break
        if not tap_text(root, "Retry"):
            time.sleep(5)
        else:
            time.sleep(8)
        root = dump_ui()
    root = shot("home")
    root = expand_navbar(root)
    w, h = screen_size()
    if not tap_text(root, "Search"):
        tap(int(w * 0.87), int(h * 0.905), wait=2)
    time.sleep(2)
    root = dump_ui()
    if not tap_text(root, "Search movies", contains=True):
        tap(w // 2, int(h * 0.12), wait=1)
    time.sleep(1)
    adb("shell", "input", "text", "Deadpool")
    root = None
    for attempt in range(12):
        time.sleep(6)
        root = dump_ui()
        t = texts(root)
        if any("Deadpool & Wolverine" in x for x in t):
            break
        if any("Couldn't load" in x for x in t):
            if tap_text(root, "Retry"):
                continue
            # No Retry node on search error: clear and retype.
            if tap_text(root, "Clear search"):
                time.sleep(1)
                adb("shell", "input", "text", "Deadpool")
    root = shot("search-results")
    tapped = False
    for n in nodes(root):
        desc = n["text"] + " " + n["desc"]
        if "Deadpool & Wolverine" in desc and n["cy"] > h * 0.15:
            tap(n["cx"], n["cy"], wait=4)
            tapped = True
            break
    if not tapped:
        return None, f"no Deadpool & Wolverine result; texts={texts(root)[:20]}"
    root = shot("detail")
    if "Deadpool" not in " ".join(texts(root)):
        return None, f"detail did not open; texts={texts(root)[:20]}"
    return root, None


def open_sheet(root):
    dl = [n for n in nodes(root)
          if n["text"] == "Download" or n["desc"] == "Download"
          or n["desc"].startswith("Download ")]
    if not dl:
        return None, f"no Download node on detail; texts={texts(root)[:20]}"
    dl.sort(key=lambda n: n["cy"])
    tap(dl[0]["cx"], dl[0]["cy"], wait=2)
    searching_shot = False
    for _ in range(30):  # up to ~2 min of provider search
        time.sleep(4)
        r = dump_ui()
        t = texts(r)
        if any("Download Quality" in x for x in t):
            time.sleep(1)
            shot("sheet-first")
            return dump_ui(), None
        if any("No Downloads Found" in x for x in t):
            shot("sheet-no-links")
            return None, "sheet reported No Downloads Found"
        if any("Searching Downloads" in x for x in t) and not searching_shot:
            searching_shot = True
            shot("searching-downloads")
    shot("sheet-timeout")
    return None, "Download Quality sheet did not appear within 120s"


def expand_sheet(root):
    w, h = screen_size()
    title = find(root, "Download Quality", contains=True)
    if title:
        hy = max(60, title["cy"] - int(h * 0.018))
        swipe(w // 2, hy, max(80, hy - int(h * 0.30)), 700)
        time.sleep(1)
    shot("sheet-expanded")
    return dump_ui()


def scan_rows(root):
    """Scroll the sheet list collecting every row until the Hindi block
    ends (first non-Hindi rows after Hindi) or no new rows appear."""
    w, h = screen_size()
    seen, order = {}, []
    no_new = 0
    for i in range(40):
        rows = parse_rows(root)
        new = 0
        for r in rows:
            k = row_key(r)
            if k not in seen:
                seen[k] = r
                order.append(r)
                new += 1
        print(f"scan {i}: visible={[ (r['title'], r['provider']) for r in rows]}"
              f" total={len(order)}", flush=True)
        hindi_seen = any(r["hindi"] for r in order)
        # Hindi rows sort first; once a full screen shows non-Hindi rows
        # below the last Hindi row, the Hindi block is fully collected.
        if hindi_seen and rows and not any(r["hindi"] for r in rows):
            break
        no_new = no_new + 1 if new == 0 else 0
        if no_new >= 3:
            break
        swipe(w // 2, h * 0.74, h * 0.50, 350)
        root = dump_ui()
        if not any("Download Quality" in x for x in texts(root)):
            # Sheet closed mid-scan (swipe dismissed it): record and stop.
            result["steps"].append(
                {"note": f"sheet closed during scan at swipe {i}"})
            break
    shot("sheet-scan-end")
    return order


def tap_chosen_row(chosen):
    """Scroll (down the list first, then back up) until the exact chosen
    row is fully visible below the sheet header, then tap its body."""
    w, h = screen_size()
    for i in range(70):
        root = dump_ui()
        if not any("Download Quality" in x for x in texts(root)):
            return False
        for r in parse_rows(root):
            if row_key(r) == row_key(chosen):
                if h * 0.34 < r["row_cy"] < h * 0.86:
                    shot("chosen-row-visible")
                    x, y = int(w * 0.38), r["row_cy"]
                    result["tap"] = {"x": x, "y": y, "row": r}
                    save()
                    print(f"tapping row body at {x},{y}: {r}", flush=True)
                    tap(x, y, wait=0.8)
                    return True
                if r["row_cy"] >= h * 0.86:
                    swipe(w // 2, h * 0.70, h * 0.56, 300)
                else:
                    swipe(w // 2, h * 0.48, h * 0.62, 300)
                break
        else:
            if i < 35:
                swipe(w // 2, h * 0.75, h * 0.45, 350)
            else:
                swipe(w // 2, h * 0.45, h * 0.75, 350)
    return False


def goto_offline():
    w, h = screen_size()
    for _ in range(3):
        root = expand_navbar(dump_ui())
        if tap_text(root, "Offline"):
            time.sleep(3)
            return shot("offline")
        adb("shell", "input", "keyevent", "4")
        time.sleep(2)
    return shot("offline-unreached")


def poll_completion(chosen, before_files, deadline):
    """Poll files/logcat/Offline until completion proof or exact failure.
    Returns (completed_bool, reason)."""
    expected = chosen["size_bytes"]
    started = time.time()
    last_bytes, last_growth = -1, time.time()
    offline_shot_done = False
    stable_final = 0
    while time.time() < deadline:
        time.sleep(15)
        files = download_files()
        new_files = {p: s for p, s in files.items()
                     if p not in before_files or s != before_files.get(p)}
        total = sum(new_files.values())
        logs = download_log_lines()
        completed_log = [ln for ln in logs if "Download completed" in ln]
        error_log = [ln for ln in logs if "Download error" in ln
                     or "Download failed" in ln
                     or "enqueue failed" in ln]
        enqueued = [ln for ln in logs if "Download enqueued" in ln]
        elapsed = int(time.time() - started)
        entry = {"row": row_key(chosen), "elapsed_sec": elapsed,
                 "files": new_files, "total_bytes": total,
                 "expected_bytes": expected,
                 "percent_of_expected": (round(100.0 * total / expected, 1)
                                         if expected else None),
                 "enqueued": enqueued[-1:], "errors": error_log[-2:]}
        result["progress"].append(entry)
        save()
        print(f"poll {elapsed}s files={new_files} "
              f"pct={entry['percent_of_expected']}", flush=True)
        if total > last_bytes:
            last_bytes, last_growth = total, time.time()
        final_files = {p: s for p, s in new_files.items()
                       if not p.endswith(".temp") and s > 0}
        temp_files = {p: s for p, s in new_files.items()
                      if p.endswith(".temp")}
        stable_final = stable_final + 1 if (final_files
                                            and not temp_files) else 0
        if not offline_shot_done and (new_files or enqueued):
            offline_shot_done = True
            root = goto_offline()
            result["offline_texts_start"] = texts(root)[:40]
            save()
        size_reached = bool(final_files) and (
            expected == 0 or max(final_files.values()) >= expected * 0.95)
        if final_files and not temp_files and stable_final >= 2 and \
                (completed_log or size_reached):
            root = goto_offline() if offline_shot_done else shot("final")
            result["offline_texts_final"] = texts(root)[:40]
            result["status"] = "completed"
            result["completion_proof"] = {
                "row": row_key(chosen),
                "final_files": final_files,
                "expected_bytes": expected,
                "completed_log": completed_log[-1:],
                "elapsed_sec": elapsed,
                "offline_texts": result["offline_texts_final"],
            }
            shot("offline-final")
            return True, "completed"
        if error_log and not temp_files and not final_files and \
                time.time() - last_growth > 120:
            shot("download-error")
            return False, (f"download error, no file progress 120s: "
                           f"{error_log[-1]}; files={new_files}")
        if elapsed > 90 and not new_files and not enqueued:
            root = dump_ui()
            t = texts(root)
            toast = [x for x in t if "download" in x.lower()
                     or "streaming" in x.lower()]
            shot("no-download-started")
            return False, ("no download file or enqueue log within 90s "
                           f"of row tap (sheet closed={not any('Download Quality' in x for x in t)}); "
                           f"visible download texts={toast}; "
                           f"log tail={logs[-3:]}")
        if time.time() - last_growth > STALL and total > 0:
            shot("download-stalled")
            return False, (f"download stalled: {total} bytes, no growth "
                           f"for {STALL}s (expected ~{expected}); "
                           f"files={new_files}; errors={error_log[-1:]}")
    shot("download-timeout")
    last = result["progress"][-1] if result["progress"] else {}
    return False, f"download did not complete before deadline; last={last}"


def main():
    ver = adb("shell", "dumpsys", "package", PKG).stdout
    vn = re.search(r"versionName=(\S+)", ver)
    vc = re.search(r"versionCode=(\d+)", ver)
    result["app_version"] = (f"{vn.group(1)} code {vc.group(1)}"
                             if vn and vc else "unknown")
    result["attempts"] = []
    save()
    print("app:", result["app_version"], flush=True)
    deadline = time.time() + TIMEOUT

    # The app process can die while the sheet renders (run 52267606512:
    # rows=78 returned, process died 4s later, back on home). Retry the
    # whole detail -> sheet -> scan flow instead of failing the run.
    rows, last_err = [], None
    for flow_attempt in range(3):
        root, err = open_deadpool_detail()
        if not err:
            root, err = open_sheet(root)
        if err:
            last_err = err
            result["attempts"].append(
                {"flow_attempt": flow_attempt + 1, "outcome": err})
            save()
            print(f"flow attempt {flow_attempt + 1} failed: {err}",
                  flush=True)
            continue
        root = expand_sheet(root)
        rows = scan_rows(root)
        if rows:
            break
        last_err = "sheet opened but no rows parsed"
    if not rows:
        return fail(f"detail/sheet flow failed after retries: {last_err}")
    result["rows_seen"] = [
        {k: r[k] for k in ("title", "subtitle", "provider", "size_bytes",
                           "hindi")} for r in rows]
    save()
    candidates = candidate_rows(rows)
    if not candidates:
        chosen, why = choose_row(rows)
        return fail(f"no practical Hindi candidate rows; choose_row={why}")
    result["candidates"] = [
        {k: r[k] for k in ("title", "subtitle", "provider", "size_bytes")}
        for r in candidates]
    save()
    print("candidates:", result["candidates"], flush=True)

    sheet_open = True
    for idx, chosen in enumerate(candidates[:4]):
        if time.time() > deadline:
            break
        result["chosen_row"] = {
            **{k: chosen[k] for k in ("title", "subtitle", "provider",
                                       "size_bytes", "quality")},
            "selection_reason": ("MovieBox 360/480 Hindi preferred"
                                 if chosen["provider"] == "MovieBox"
                                 and chosen["quality_rank"] in (360, 480)
                                 else "smallest practical Hindi "
                                      "non-torrent by size"),
            "attempt": idx + 1}
        save()
        print(f"attempt {idx + 1}: {result['chosen_row']}", flush=True)
        if not sheet_open:
            # Back on detail (or Offline): return to detail, reopen sheet
            # (provider search is cached in-app for 10 minutes).
            for _ in range(4):
                root = dump_ui()
                if find(root, "Download") and \
                        any("Deadpool" in x for x in texts(root)):
                    break
                adb("shell", "input", "keyevent", "4")
                time.sleep(2)
            root, err = open_sheet(dump_ui())
            if err:
                result["attempts"].append(
                    {"row": row_key(chosen), "outcome": f"reopen: {err}"})
                save()
                continue
            sheet_open = True
        before_files = download_files()
        if not tap_chosen_row(chosen):
            shot("chosen-row-not-refound")
            result["attempts"].append(
                {"row": row_key(chosen),
                 "outcome": "row not refound in sheet"})
            save()
            sheet_open = any("Download Quality" in x
                             for x in texts(dump_ui()))
            continue
        sheet_open = False
        shot("after-row-tap")  # toast capture, ~1s after tap
        completed, reason = poll_completion(chosen, before_files, deadline)
        result["attempts"].append({"row": row_key(chosen),
                                   "outcome": reason})
        save()
        if completed:
            finish()
            return 0
        print(f"attempt {idx + 1} failed: {reason}", flush=True)
    return fail("no candidate row completed; attempts="
                + json.dumps(result["attempts"]))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        import traceback
        traceback.print_exc()
        result["status"] = "failed"
        result["failure_reason"] = f"tester exception: {e!r}"
        try:
            shot("tester-exception")
        except Exception:
            pass
        finish()
        sys.exit(1)
