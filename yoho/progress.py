"""Audio coverage and session-only, conservative ETA; never learn from old runs."""
import math,time


def union(ranges):
    result=[]
    for start,end in sorted(ranges):
        if not all(math.isfinite(v) for v in (start,end)) or end<=start:continue
        start=max(0,float(start));end=float(end)
        if result and start<=result[-1][1]:result[-1][1]=max(end,result[-1][1])
        else:result.append([start,end])
    return result


def length(ranges):return sum(b-a for a,b in union(ranges))


def completed_ranges(doc):
    data=doc.resume_data;windows=data.get('windows')
    if windows:
        return union(windows[i] for i in set(data.get('completed',[])) if type(i) is int and 0<=i<len(windows))
    if data.get('until',0)>0:return [[0,float(data['until'])]]
    return union((s.start,s.end) for s in doc.segments if not s.revision_unmatched)


def amounts(doc,total_hint=0):
    data=doc.resume_data
    total=max(float(data.get('duration',0)),total_hint,max((s.end for s in doc.segments),default=0))
    windows=data.get('windows')
    if windows:
        silent=set(data.get('silent_windows',[]))
        done=set(data.get('completed',[]))
        work=length(w for i,w in enumerate(windows) if i not in silent)
        worked=length(w for i,w in enumerate(windows) if i in done and i not in silent)
        covered=length(w for i,w in enumerate(windows) if i in done or i in silent)
    else:
        work=total;worked=length(completed_ranges(doc));covered=worked
    if data.get('complete'):covered=total;worked=work
    return total,min(total,covered),work,min(work,worked)


class Estimate:
    def __init__(self,doc,total=0,clock=time.monotonic):
        self.clock=clock;self.started=clock();self.last_time=self.started
        self.total_hint=total
        _,_,_,done=amounts(doc,total)
        self.baseline=done;self.last_done=done;self.samples=[];self.doc=doc

    def observe(self,doc):
        now=self.clock();done=amounts(doc,self.total_hint)[3]
        if done>self.last_done:
            elapsed=now-self.last_time
            if elapsed>.01:self.samples.append(elapsed/(done-self.last_done))
            self.last_done=done;self.last_time=now
        self.doc=doc

    def remaining(self):
        total,covered,work,done=amounts(self.doc,self.total_hint)
        if len(self.samples)<2 or done<=self.baseline:return None
        # Slow recent observations and cumulative current-session speed both count.
        recent=sorted(self.samples[-8:]);slow=recent[min(len(recent)-1,math.ceil(len(recent)*.75)-1)]
        rate=max(slow,(self.clock()-self.started)/(done-self.baseline))
        left=max(0,work-done)
        if left==0:return None  # Final speaker/model work may still be running.
        return left*rate*1.25,left*rate*1.75


def span(seconds):
    minutes=max(1,math.ceil(seconds/60))
    return f'{minutes//60}시간 {minutes%60}분' if minutes>=60 else f'{minutes}분'


def clock_text(seconds):
    seconds=max(0,int(seconds));return f'{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}'
