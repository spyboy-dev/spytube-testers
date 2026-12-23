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
shot('01-home.png')
root=dump()
for n in root.iter():
 v=(n.get('text','')+' '+n.get('content-desc','')).strip()
 if v in ('Home','Movies','Live TV','Offline','Search'): print('TABNODE',v,n.get('bounds'),n.get('clickable'))
print('offline tap',tap_text('Offline',exact=True)); time.sleep(3); print('after offline',texts(dump())[:20])
shot('02-offline.png')
print('torrents tap',tap_text('Torrents',exact=True))
shot('03-torrents.png')
print('search field tap',tap_text('Search torrents'))
adb('shell','input','text','Deadpool%20Wolverine%202024'); time.sleep(1)
adb('shell','input','keyevent','66'); time.sleep(30)
shot('04-results.png')
root=dump(); t=texts(root)
open(os.path.join(OUT,'texts.json'),'w').write(json.dumps(t,indent=1))
verdict={k:any(k.lower() in x.lower() for x in t) for k in ['Sort','Quality','Language','Provider','Size','Seeders','Date','ExT','Trove','LimeTorrents','rutor','RESULTS']}
print('VERDICT',json.dumps(verdict))
adb('shell','logcat','-d','-t','300')
