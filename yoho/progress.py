"""Audio coverage and elapsed-time formatting."""
import math


def union(ranges):
    result=[]
    for start,end in sorted(ranges):
        if not all(math.isfinite(v) for v in (start,end)) or end<=start:continue
        start=max(0,float(start));end=float(end)
        if result and start<=result[-1][1]:result[-1][1]=max(end,result[-1][1])
        else:result.append([start,end])
    return result


def length(ranges):return sum(b-a for a,b in union(ranges))


def completed_window_indices(data):
    total = len(data.get('windows') or ())
    failed = set(data.get('empty_windows') or ())
    return {index for index in data.get('completed', ())
            if type(index) is int and 0 <= index < total and index not in failed}


def completed_ranges(doc):
    data=doc.resume_data;windows=data.get('windows')
    if windows:
        return union(windows[index] for index in completed_window_indices(data))
    if data.get('until',0)>0:return [[0,float(data['until'])]]
    return union((s.start,s.end) for s in doc.segments if not s.revision_unmatched)


def amounts(doc,total_hint=0):
    data=doc.resume_data
    total=max(float(data.get('duration',0)),total_hint,max((s.end for s in doc.segments),default=0))
    windows=data.get('windows')
    if windows:
        silent=set(data.get('silent_windows',[]))
        done=completed_window_indices(data)
        work=length(w for i,w in enumerate(windows) if i not in silent)
        worked=length(w for i,w in enumerate(windows) if i in done and i not in silent)
        covered=length(w for i,w in enumerate(windows) if i in done or i in silent)
    else:
        work=total;worked=length(completed_ranges(doc));covered=worked
    if data.get('complete') and not data.get('empty_windows'):covered=total;worked=work
    return total,min(total,covered),work,min(work,worked)


def clock_text(seconds):
    seconds=max(0,int(seconds));return f'{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}'
