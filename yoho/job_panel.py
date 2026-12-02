"""Readable progress outside the bar, with remaining-work estimates on resumes."""
import time
from PySide6.QtCore import QObject,QTimer
from .progress import Estimate,amounts,clock_text,span


class JobPanel(QObject):
    def __init__(self,window):
        super().__init__(window);self.window=window;self.kind=None;self.estimate=None
        self.percent=0;self.started=0
        self.timer=QTimer(self);self.timer.setInterval(1000);self.timer.timeout.connect(self.refresh)

    def start(self,kind):
        self.kind=kind;self.percent=0;self.started=time.monotonic()
        self.estimate=Estimate(self.window.doc,self.window.player.duration()/1000) if self.window.doc else None
        self.timer.start();self.refresh()

    def observe(self,doc):
        if self.estimate:self.estimate.observe(doc)
        self.refresh()

    def progress(self,value):
        self.percent=value;self.refresh()

    def finish(self):
        self.timer.stop();self.kind=None;self.refresh()

    def refresh(self):
        w=self.window
        if w.doc is None:
            w.progress.hide();w.progress_caption.hide();w.timing_caption.hide();return
        w.progress_caption.show();w.timing_caption.setVisible(bool(self.kind) or bool(w.doc.resume_data and not w.doc.resume_data.get('complete')))
        total,covered,_,_=amounts(w.doc,w.player.duration()/1000)
        ratio=round(100*covered/total) if total else 0
        if self.kind in ('speakers','expressions'):
            label='화자 분석' if self.kind=='speakers' else '비언어 분석'
            w.progress_caption.setText(f'{label} · {self.percent}%')
            eta=None
            if 10<=self.percent<100 and time.monotonic()-self.started>=3:
                base=(time.monotonic()-self.started)*(100-self.percent)/self.percent
                eta=(base*1.25,base*1.75)
            value=self.percent
        else:
            w.progress_caption.setText(f'음성 변환 · {clock_text(covered)} / {clock_text(total)} 완료 · {ratio}%' if total else '녹음 길이 확인 중…')
            eta=self.estimate.remaining() if self.kind and self.estimate else None
            value=ratio
        if self.kind:
            elapsed=clock_text(time.monotonic()-self.started)
            tail=f'예상 남은 시간 약 {span(eta[0])} ~ {span(eta[1])}' if eta else ('마무리 중 · 남은 시간 계산 중' if value>=100 else '처리 속도 측정 중…')
            w.timing_caption.setText(f'이번 실행 경과 {elapsed} · {tail}')
        else:
            w.timing_caption.setText('완료된 구간과 수정 내용은 저장됩니다.' if not w.doc.resume_data or w.doc.resume_data.get('complete') else '미완료 구간이 있습니다. 전사 이어서로 계속할 수 있습니다.')
        w.progress.setRange(0,100);w.progress.setValue(value);w.progress.setVisible(bool(total) or self.kind is not None)
