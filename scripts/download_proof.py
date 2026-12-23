import os, re, subprocess, sys, time, json
OUT = sys.argv[1] if len(sys.argv) > 1 else 'results/download-proof'
os.makedirs(OUT, exist_ok=True)
PKG = 'com.spytube.app'

def sh(*args, timeout=30):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except Exception as e:
        return f'ERR {e}'

def adb(*args, timeout=30):
    return sh('adb', *args, timeout=timeout)

def shot(name):
    adb('shell', 'screencap', '-p', '/sdcard/shot.png')
    adb('pull', '/sdcard/shot.png', os.path.join(OUT, name))
    print('shot', name, flush=True)

def dump():
    adb('shell', 'uiautomator', 'dump', '/sdcard/ui.xml')
    return adb('shell', 'cat', '/sdcard/ui.xml')

def nodes(xml):
    out = []
    for m in re.finditer(r'<node[^>]*>', xml):
        tag = m.group(0)
        def attr(k):
            mm = re.search(k + r'="([^"]*)"', tag)
            return mm.group(1) if mm else ''
        b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', tag)
        if not b:
            continue
        x1, y1, x2, y2 = map(int, b.groups())
        out.append({'text': attr('text'), 'desc': attr('content-desc'),
                    'cx': (x1 + x2) // 2, 'cy': (y1 + y2) // 2,
                    'x1': x1, 'y1': y1, 'x2': x2, 'y2': y2})
    return out

def texts(xml):
    return [n['text'] or n['desc'] for n in nodes(xml) if n['text'] or n['desc']]

def tap_node(n):
    adb('shell', 'input', 'tap', str(n['cx']), str(n['cy']))

def tap_text(want, exact=False, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        xml = dump()
        for n in nodes(xml):
            label = n['text'] or n['desc']
            if (label == want) if exact else (want.lower() in label.lower()):
                tap_node(n)
                print('tapped', want, label, flush=True)
                return True
        time.sleep(1)
    print('not found', want, flush=True)
    return False

def swipe(x1, y1, x2, y2, ms=400):
    adb('shell', 'input', 'swipe', str(x1), str(y1), str(x2), str(y2), str(ms))

verdict = {}
adb('logcat', '-c')
adb('shell', 'pm', 'clear', PKG)
adb('shell', 'pm', 'grant', PKG, 'android.permission.ACCESS_FINE_LOCATION')
adb('shell', 'pm', 'grant', PKG, 'android.permission.ACCESS_COARSE_LOCATION')
time.sleep(1)
# Splash frames from cold start
adb('shell', 'am', 'start', '-n', f'{PKG}/.SplashActivity')
for i in range(5):
    shot(f'00-splash-frame-{i}.png')
    time.sleep(0.35)
time.sleep(3)
shot('01-after-splash.png')
xml = dump()
verdict['after_splash_texts'] = texts(xml)[:40]
tap_text('Start Watching', timeout=8)
time.sleep(3)
shot('02-home.png')
# Search Deadpool
if not tap_text('Search', timeout=10):
    adb('shell', 'input', 'tap', '900', '2250')
time.sleep(2)
shot('03-search.png')
xml = dump()
# tap search field: first EditText-like wide node near top
ns = nodes(xml)
field = None
for n in ns:
    if 'Search movies' in (n['text'] or n['desc']):
        field = n
        break
if field is None:
    for n in ns:
        if n['y1'] > 1500 and (n['x2'] - n['x1']) > 500:
            field = n
            break
if field:
    tap_node(field)
time.sleep(1)
adb('shell', 'input', 'text', 'Deadpool')
time.sleep(5)
for _ in range(15):
    xml = dump()
    if any('Deadpool' in t for t in texts(xml)):
        break
    time.sleep(2)
shot('04-search-results.png')
xml = dump()
verdict['search_texts'] = texts(xml)[:40]
# tap first Deadpool result below search field
tapped = False
for n in nodes(xml):
    label = n['text'] or n['desc']
    if 'Deadpool' in label and n['y1'] > 350:
        tap_node(n)
        tapped = True
        print('tapped result', label, flush=True)
        break
if not tapped:
    adb('shell', 'input', 'tap', '300', '700')
time.sleep(5)
shot('05-detail.png')
xml = dump()
verdict['detail_texts'] = texts(xml)[:60]
# Download button
dl = None
for n in nodes(xml):
    label = (n['text'] or n['desc']).lower()
    if 'download' in label:
        dl = n
        break
if dl:
    tap_node(dl)
else:
    adb('shell', 'input', 'tap', '750', '1400')
time.sleep(1.2)
shot('06-searching-downloads-droplet.png')
xml = dump()
verdict['loading_texts'] = texts(xml)[:30]
time.sleep(1.5)
shot('06b-searching-downloads-droplet.png')
# wait sheet
sheet_texts = []
for i in range(30):
    xml = dump()
    sheet_texts = texts(xml)
    if any('Select Quality' in t or '1080p' in t or '2160p' in t for t in sheet_texts):
        break
    time.sleep(2)
shot('07-download-sheet.png')
verdict['sheet_texts_first'] = sheet_texts[:80]
# drag sheet up then scroll collecting torrent/hindi
swipe(540, 1500, 540, 700, 500)
time.sleep(1)
shot('07b-download-sheet-expanded.png')
all_texts = list(sheet_texts)
torrent_shots = 0
for i in range(4):
    xml = dump()
    ts = texts(xml)
    all_texts += ts
    if any(t.strip() == 'Torrent' for t in ts) and torrent_shots < 3:
        shot(f'08-download-torrent-{torrent_shots}.png')
        torrent_shots += 1
    swipe(540, 1900, 540, 900, 450)
    time.sleep(1.2)
xml = dump()
all_texts += texts(xml)
shot('08b-download-sheet-end.png')
verdict['torrent_chip_exact_seen'] = any(t.strip() == 'Torrent' for t in all_texts)
verdict['torrent_chip_long_seen'] = [t for t in all_texts if t.startswith('Torrent ')][:10]
verdict['hindi_seen'] = any('Hindi' in t for t in all_texts)
verdict['sheet_texts_all_sample'] = all_texts[:160]
# back to detail, play
adb('shell', 'input', 'keyevent', '4')
time.sleep(1.5)
xml = dump()
play = None
for n in nodes(xml):
    label = (n['text'] or n['desc']).strip().lower()
    if label == 'play':
        play = n
        break
if play:
    tap_node(play)
else:
    tap_text('Play', timeout=5)
time.sleep(8)
shot('09-player.png')
xml = dump()
verdict['player_texts'] = texts(xml)[:60]
# tap centre to show controls
adb('shell', 'input', 'tap', '540', '540')
time.sleep(1)
shot('09b-player-controls.png')
# Cast
cast_tapped = tap_text('Cast', timeout=3)
if not cast_tapped:
    adb('shell', 'input', 'tap', '2120', '90')
time.sleep(3)
shot('10-cast-sheet-droplet.png')
xml = dump()
verdict['cast_texts'] = texts(xml)[:60]
verdict['cast_quot_entity_seen'] = any('&quot;' in t for t in verdict['cast_texts'])
adb('shell', 'input', 'keyevent', '4')
time.sleep(1)
adb('shell', 'input', 'tap', '540', '540')
time.sleep(1)
# Quality
q = tap_text('Quality', timeout=6)
if not q:
    adb('shell', 'input', 'tap', '1160', '990')
time.sleep(3)
shot('11-video-quality-droplet.png')
xml = dump()
qtexts = texts(xml)
verdict['quality_texts_first'] = qtexts[:80]
qall = list(qtexts)
qshots = 0
for i in range(8):
    xml = dump()
    ts = texts(xml)
    qall += ts
    if any(t.strip() == 'Torrent' for t in ts) and qshots < 2:
        shot(f'12-quality-torrent-{qshots}.png')
        qshots += 1
    swipe(540, 1900, 540, 1000, 450)
    time.sleep(1.2)
verdict['quality_torrent_chip_exact'] = any(t.strip() == 'Torrent' for t in qall)
verdict['quality_torrent_chip_long'] = [t for t in qall if t.startswith('Torrent ')][:10]
verdict['quality_texts_sample'] = qall[:160]
log = adb('logcat', '-d', '-t', '600')
open(os.path.join(OUT, 'logcat.txt'), 'w').write(log)
verdict['crash'] = 'FATAL EXCEPTION' in log and PKG in log
json.dump(verdict, open(os.path.join(OUT, 'verdict.json'), 'w'), indent=2)
print(json.dumps(verdict, indent=2)[:4000], flush=True)
