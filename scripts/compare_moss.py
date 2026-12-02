import sys
import json
import socket
import time
import re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from yoho.engine import transcribe

def distance(a,b):
    row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        nxt=[i]
        for j,y in enumerate(b,1):
            nxt.append(min(nxt[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=nxt
    return row[-1]

root=Path(__file__).resolve().parents[1]
def blocked(*a,**k): raise RuntimeError("Network blocked")
socket.socket.connect=blocked
socket.create_connection=blocked
results=[]
for filename,language,count in [("korean.flac","ko",None),("edacc-dialogue.wav","en",None),
                                 ("1-two-speakers-en.wav","en",2)]:
    start=time.perf_counter()
    doc=transcribe(root/"samples"/filename,key="moss",language=language,num_speakers=count,status=print)
    record={"file":filename,"seconds":round(time.perf_counter()-start,2),
            "detected":doc.detected_speakers,"requested":count,
            "segments":[{"start":s.start,"end":s.end,"speaker":s.speaker,"text":s.text} for s in doc.segments]}
    if language=="ko":
        reference=json.loads((root/"samples/korean-reference.json").read_text(encoding="utf-8"))["text"]
        norm=lambda s:re.sub(r"[^가-힣a-z0-9]","",s.lower())
        ref=norm(reference);hyp=norm(" ".join(s.text for s in doc.segments))
        record.update(reference=reference,cer=distance(ref,hyp)/len(ref))
    results.append(record)
    doc.save(root/f"samples/moss-{Path(filename).stem}.yoho.json")
    print(json.dumps(record,ensure_ascii=False),flush=True)
(root/"docs/moss-comparison.json").write_text(json.dumps({"network":"blocked","results":results},ensure_ascii=False,indent=2),encoding="utf-8")
