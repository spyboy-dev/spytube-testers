#!/usr/bin/env python3
import os,re,subprocess,sys,time,xml.etree.ElementTree as ET,json
OUT=sys.argv[1]; os.makedirs(OUT,exist_ok=True)
def adb(*a,t=60): return subprocess.run(['adb',*a],capture_output=True,text=True,timeout=t)
def dump():
 adb('shell','uiautomator','dump','/sdcard/w.xml'); x=adb('shell','cat','/sdcard/w.xml').stdout
 try: return ET.fromstring(x)
 except Exception: return None
def texts(root):
 return [n.get('text','') or n.get('content-desc','') for n in root.iter() if (n.get('text') or n.get('content-desc'))] if root is not None else []
def tap_text(label,exact=False):
 root=dump()
 for n in root.iter() if root is not None else []:
  v=n.get('text','') or n.get('content-desc','')
  if (v==label if exact else label.lower() in v.lower()):
   m=re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]',n.get('bounds',''))
   if m:
    x=(int(m[1])+int(m[3]))//2; y=(int(m[2])+int(m[4]))//2
    adb('shell','input','tap',str(x),str(y)); time.sleep(2); return True
 return False
def shot(name):
 with open(os.path.join(OUT,name),'wb') as f: f.write(subprocess.run(['adb','exec-out','screencap','-p'],capture_output=True).stdout)
adb('shell','monkey','-p','com.spytube.app','-c','android.intent.category.LAUNCHER','1'); time.sleep(8)
print('welcome tap',tap_text('Start Watching',exact=True)); time.sleep(2); shot('01-home.png')
ok=False
for attempt in range(12):
    ok=tap_text('Offline',exact=True)
    print('offline attempt',attempt,ok,texts(dump())[-8:])
    if ok: break
    time.sleep(2)
time.sleep(3); print('after offline',texts(dump())[:20])
shot('02-offline.png')
root=dump()
for n in root.iter():
    v=(n.get('text','')+'|'+n.get('content-desc',''))
    if 'Torrents' in v or 'Downloads' in v: print('SEGNODE',v,n.get('bounds'),n.get('clickable'),n.get('class'))
print('torrents tap',tap_text('Torrents',exact=True)); time.sleep(2); print('torrents texts',texts(dump())[:15])
shot('03-torrents.png')
adb('shell','input','tap','400','357'); time.sleep(2)
adb('shell','input','text','Deadpool%20Wolverine%202024'); time.sleep(1)
adb('shell','input','tap','937','357'); time.sleep(35)
shot('04-results.png')
root=dump(); t=texts(root)
open(os.path.join(OUT,'texts.json'),'w').write(json.dumps(t,indent=1))
print('filter tap',tap_text('Filter',exact=True)); time.sleep(3)
shot('05-filter-sheet.png')
root=dump(); t2=texts(root)
open(os.path.join(OUT,'sheet-texts.json'),'w').write(json.dumps(t2,indent=1))
print('hindi tap',tap_text('Hindi',exact=True)); time.sleep(1)
print('apply tap',tap_text('Apply',exact=True)); time.sleep(3)
shot('06-filtered-hindi.png')
root=dump(); t3=texts(root)
open(os.path.join(OUT,'filtered-texts.json'),'w').write(json.dumps(t3,indent=1))
verdict={k:any(k.lower()==x.lower() for x in t2) for k in ['Filter','Sort','Quality','Language','Provider','Size','Seeders','Date added','All','Today','Week','Month','Year','Newest','Oldest','Apply','Clear']}
verdict['results_has_filter_button']=any(x.startswith('Filter') for x in t)
verdict['filtered_has_filter_count']=any(x.startswith('Filter') and '1' in x for x in t3)
print('VERDICT',json.dumps(verdict))
adb('shell','logcat','-d','-t','300')
