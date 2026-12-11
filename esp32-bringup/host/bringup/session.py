"""Thread-safe capture model shared by GUI, CLI and offline protocol tests."""
from collections import deque
from datetime import datetime
import csv
import json
import re
from pathlib import Path
import threading
import time
from .protocol import LineDecoder, Event, Response, Noise, Malformed
from .stats import RunStats

class Session:
    def __init__(self, output_root: Path, source='hardware'):
        self.lock=threading.RLock();self.source=source
        self.directory=Path(output_root)/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'-'+source)
        self.directory.mkdir(parents=True,exist_ok=False)
        self.csv_path=self.directory/'packets.csv'
        self.csv_file=self.csv_path.open('w',encoding='utf-8-sig',newline='')
        self.csv=csv.writer(self.csv_file)
        self.csv.writerow(['host_perf_ns','category','run','seq','board_us','x','y','event_type',
                           'confidence','disposition','raw'])
        self.raw_file=(self.directory/'raw.bin').open('wb')
        self.decoder=LineDecoder();self.runs=[];self.active=None;self.boot=None
        self.info=None;self.selftest=None;self.info_history=[];self.selftest_history=[];self.metadata={};self.pressed=False;self.parse_errors=0;self.noise=0
        self.orphans=0;self.bytes_received=0;self.responses=0;self.closed=False
        self.latest=None;self.visual=deque(maxlen=4096);self.clear_visual=True
        self.display_sampled_out=0;self.display_overflow=0
        self.notes=[];self.messages=deque(maxlen=200);self.rtt=[];self.last_flush=time.monotonic()
    def note(self,message):
        with self.lock:
            self.messages.append(message);self.notes.append(message)
    def _end(self,reason,counts=None):
        if self.active:self.active.finish(counts,reason)
        self.active=None;self.pressed=False;self.latest=None
        self.visual.clear();self.clear_visual=True
    def interrupt(self,reason):
        with self.lock:
            self._end(reason)
            self.info=None;self.selftest=None
    def ingest(self,chunk,arrival_ns=None):
        with self.lock:
            if self.closed:return []
            now=time.perf_counter_ns() if arrival_ns is None else arrival_ns
            self.raw_file.write(chunk);self.bytes_received+=len(chunk)
            frames=self.decoder.feed(chunk)
            for f in frames:
                disposition=''
                if isinstance(f,Event):
                    if self.active is None or f.run!=self.active.run:
                        self.orphans+=1;disposition='foreign_or_inactive_run'
                    else:
                        dup=self.active.duplicates;old=self.active.out_of_order
                        accepted=self.active.add(f,now/1e9)
                        disposition=('accepted' if accepted else 'duplicate' if self.active.duplicates>dup
                                     else 'out_of_order' if self.active.out_of_order>old else 'ignored')
                        if accepted:
                            self.pressed=self.active.pressed;self.latest=f
                            if len(self.visual)==self.visual.maxlen:self.display_overflow+=1
                            self.visual.append(f)
                    self.csv.writerow([now,'event',f.run,f.seq,f.t_us,f.x,f.y,f.kind,
                                       f.confidence,disposition,f.raw])
                    continue
                if isinstance(f,Response):
                    self.responses+=1
                    b=f.data.get('boot')
                    if b is not None:
                        if self.boot is not None and b!=self.boot:
                            self._end('device_reset');self.info=None;self.selftest=None
                        self.boot=b
                    if f.kind=='BOOT':
                        self._end('device_reset');self.info=None;self.selftest=None
                    elif f.kind=='INFO':
                        self.info=f.data;self.info_history.append(f.data)
                    elif f.kind=='SELFTEST':
                        self.selftest=f.data;self.selftest_history.append(f.data)
                    elif f.kind=='START':
                        if (isinstance(f.data.get('run'),str) and re.fullmatch(r'[0-9a-fA-F]{8}',f.data['run']) and f.data.get('rate_hz') in (10,50,100)):
                            self._end('replaced_by_start')
                            self.active=RunStats(f.data['run'],f.data['rate_hz'],self.source)
                            self.active.preflight=dict(device_info=self.info,selftest=self.selftest)
                            self.runs.append(self.active)
                        else:self.parse_errors+=1
                    elif f.kind=='STOP' and self.active and f.data.get('run')==self.active.run:
                        self._end('stopped',f.data)
                    self.messages.append(f'{f.kind}: {json.dumps(f.data,ensure_ascii=False)}')
                    category='response'
                elif isinstance(f,Malformed):self.parse_errors+=1;category='malformed'
                else:self.noise+=1;category='noise'
                self.csv.writerow([now,category,'','','','','','','','',f.raw])
            if time.monotonic()-self.last_flush>=1:
                self.csv_file.flush();self.raw_file.flush();self.last_flush=time.monotonic()
            return frames
    def take_visual(self):
        with self.lock:
            frames=list(self.visual);self.visual.clear()
            self.display_sampled_out+=max(0,len(frames)-1)
            result=(self.clear_visual,frames,self.latest,self.pressed)
            self.clear_visual=False
            return result
    def snapshot(self):
        with self.lock:
            return dict(source=self.source,device_info=self.info,selftest=self.selftest,
                        device_info_history=list(self.info_history),selftest_history=list(self.selftest_history),
                        metadata=dict(self.metadata),notes=list(self.notes),active_run=self.active.run if self.active else None,pressed=self.pressed,
                        bytes_received=self.bytes_received,parse_errors=self.parse_errors,
                        noise_lines=self.noise,orphan_events=self.orphans,responses=self.responses,
                        display_sampled_out=self.display_sampled_out,display_queue_overflow=self.display_overflow,
                        display_note='sampled_out counts cursor coalescing; path queue overflow is separate',
                        runs=[s.summary() for s in self.runs],ping_rtt_ms=list(self.rtt[-1000:]),
                        capture_directory=str(self.directory),closed=self.closed)
    def export(self):
        with self.lock:
            if not self.closed:self.csv_file.flush();self.raw_file.flush()
            path=self.directory/'summary.json'
            # Export is a snapshot, not a claim that an unfinished run passed.
            from .workflow import evaluate
            result=self.snapshot();result['assessment']=evaluate(result)
            path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
            return path
    def close(self):
        with self.lock:
            if self.closed:return
            self._end('disconnected');self.export()
            self.csv_file.close();self.raw_file.close();self.closed=True
            self.export()
