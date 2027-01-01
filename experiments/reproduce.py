"""Reproduce the report measurements offline with no camera or system mouse input."""
import sys, json, runpy
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from app.control.cursor import PrecisionCursorController
from app.control.medium_speed_cursor import MediumSpeedCursor
from app.control.mouth_click import WideMouthCommandDetector,FastGameClickDetector
from app.control.native_status_overlay import active_progress
def disp(gear,delta):
    x,y=960.,540.
    if gear==1:
        ctrl=MediumSpeedCursor()
        ctrl.enter(0,0,x,y)
    else:
        ctrl=PrecisionCursorController(screen_w=1920,screen_h=1080)
        ctrl.calibrate(0.,0.,x=x,y=y)
        if gear==2: ctrl.enter_fine(0,0)
    for i in range(5): result=ctrl.update(delta,0.)
    return result[0]-x
D={}
D['angle']=[[i/1000,*[disp(g,i/1000) for g in range(3)]] for i in range(0,201,1)]
c=WideMouthCommandDetector()
D['settings']=[c.config.click_hold_seconds,c._double_ready_elapsed(),c._drag_ready_elapsed()]
def sample(length,defect=False,game=False):
    det=FastGameClickDetector() if game else WideMouthCommandDetector()
    det.update(0.,0.)
    events=[]
    for i in range(0,length+1,10):
        if defect and 610<=i<1010:continue
        e=det.update(.88,1+i/1000)
        if e:events.append(e)
    time=det._verified_elapsed
    label=active_progress(det.click_progress(5),det.double_progress(5),det.drag_progress(5),0,False)[2] if not game else '-'
    for i in range(1,46):
        e=det.update(.0, 1+(length+10*i)/1000)
        if e:events.append(e)
    return (length,round(time,4),label,events)
D['thresholds']=[sample(i) for i in [640,660,1540,1560,2440,2460]]
D['gap']=[sample(1600),sample(1600,True)]
D['game']=[sample(i,False,True) for i in [90,110,2500]]
D['sweep']=[]
for step in [10,20,40,50]:
    successes=0
    issues=[]
    for i in range(0,3001,step):
        t=i/1000
        
        expected=['cancel','click','double_click','drag_start'][sum(i>=j for j in (650,1550,2450))]
        det=WideMouthCommandDetector()
        det.update(0.,0.)
        e=[]
        for ts in range(0,i+1,step):
            event=det.update(.88,1+ts/1000)
            if event:e.append(event)
        for j in range(1,50):
            event=det.update(.0,1+(i+step*j)/1000)
            if event:e.append(event)
        if e==[expected]:successes+=1
        else:issues.append([i,e,expected])
    D['sweep'].append([step,successes,issues])
sc=runpy.run_path(str(ROOT/'tests/test_control_scenarios.py'))
replay=sc['replay']
seq=(("wide",57),("neutral",12),("smile",22),("neutral",22),("lost",2),("neutral",18),("wide",18),("neutral",12))
events,hud,results=replay(*seq,lesson="drag")
D["drag"]=[seq,events,results]
states=[]
for i,h in enumerate(hud):
    k=(h['state'],h['held'],h.get('dragging'))
    if not states or k!=states[-1][1]:states.append((i,k))
D['states']=states
D["edge"]=[]
for start in [1,2,10,100,1000,10000,100000,564100]:
    for gap in [10,50]:
        line=[]
        for i in [650,1550,2450]:
            obj=WideMouthCommandDetector()
            obj.update(0.0,0.)
            for m in range(0,i+1,gap):
                obj.update(.88,start+m/1000)
            ti=obj._verified_elapsed
            scn=[]
            for m in range(1,50):
                ret=obj.update(.0,start+(i+m*gap)/1000)
                if ret:scn.append(ret)
            line.append([ti,scn])
        D["edge"].append([start,gap,line])
print("Angle (rad), fast/medium/slow (px):")
for i in (20,100,200):
    print([round(x,2) for x in D["angle"][i]])
print("Sampling interval (ms), matched cases, differences:", D["sweep"])
print("Without/with a sampling gap:",D["gap"])
print("Button sequence:",D["drag"][1])
target=Path(__file__).with_name('labdata.json')
target.write_text(json.dumps(D,ensure_ascii=False,indent=2),encoding='utf-8')
print("Saved",target.name)
