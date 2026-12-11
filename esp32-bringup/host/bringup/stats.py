"""Measurement definitions: sequence loss != timing jitter != display sampling."""
from bisect import bisect_left
from collections import deque
import math

class Intervals:
    """Online all-sample mean/std; percentiles over the latest 60,000 samples."""
    def __init__(self):
        self.n=0; self.mean=0.; self.m2=0.; self.lo=None; self.hi=None
        self.recent=deque(maxlen=60000)
    def add(self, x):
        if not math.isfinite(x): return
        self.n+=1; delta=x-self.mean; self.mean+=delta/self.n
        self.m2+=delta*(x-self.mean)
        self.lo=x if self.lo is None else min(x,self.lo)
        self.hi=x if self.hi is None else max(x,self.hi)
        self.recent.append(x)
    def summary(self):
        a=sorted(self.recent)
        def p(q): return a[min(len(a)-1, math.ceil(q*len(a))-1)] if a else None
        return dict(count=self.n,mean=self.mean if self.n else None,min=self.lo,max=self.hi,
                    std=math.sqrt(max(0,self.m2/self.n)) if self.n else None,
                    p50=p(.5),p95=p(.95),p99=p(.99),percentile_samples=len(a),
                    percentile_scope='latest_60000',unit='us')

class SequenceSet:
    """Sorted inclusive ranges keep normal in-order captures at O(1) storage."""
    def __init__(self): self.ranges=[]; self.count=0
    def add(self, seq):
        a=self.ranges; i=bisect_left(a,(seq+1,))-1
        if i>=0 and a[i][0]<=seq<=a[i][1]: return False
        left=i>=0 and a[i][1]+1==seq
        right=i+1<len(a) and a[i+1][0]==seq+1
        if left and right: a[i]=(a[i][0],a[i+1][1]); a.pop(i+1)
        elif left: a[i]=(a[i][0],seq)
        elif right: a[i+1]=(seq,a[i+1][1])
        else: a.insert(i+1,(seq,seq))
        self.count+=1
        return True

class RunStats:
    def __init__(self, run, rate, source='hardware'):
        self.run=run; self.rate=rate; self.source=source; self.preflight=None
        self.seen=SequenceSet(); self.highest=0; self.duplicates=0; self.out_of_order=0
        self.foreign=0; self.clock_errors=0; self.board=Intervals(); self.arrival=Intervals()
        self.last_board=None; self.last_arrival=None; self.final=None; self.reason='running'
        self.pressed=False; self.lifecycle_errors=0; self.needs_resync=False
    def add(self,e,arrival_s):
        if e.run!=self.run: self.foreign+=1; return False
        if not self.seen.add(e.seq): self.duplicates+=1; return False
        if e.seq<self.highest: self.out_of_order+=1; return False
        gap=e.seq!=self.highest+1
        if gap: self.needs_resync=True
        if self.last_board is not None:
            dt=e.t_us-self.last_board
            if dt<0: self.clock_errors+=1
            else: self.board.add(dt)
            self.arrival.add((arrival_s-self.last_arrival)*1e6)
        self.highest=e.seq; self.last_board=e.t_us; self.last_arrival=arrival_s
        # After loss we cannot infer the missing down/up; resync from current event.
        if not self.needs_resync:
            if (e.kind in (0,2) and self.pressed) or (e.kind in (1,3) and not self.pressed):
                self.lifecycle_errors+=1
        self.pressed=e.kind in (1,2)
        self.needs_resync=False
        return True
    def finish(self,counts=None,reason='stopped'):
        self.final=counts; self.reason=reason; self.pressed=False
    def summary(self):
        f=self.final
        valid=False
        if f:
            keys=('generated','sent','tx_dropped','missed_periods')
            valid=(f.get('run')==self.run and all(type(f.get(k)) is int and f[k]>=0 for k in keys))
            if valid:
                valid=(f['sent']+f['tx_dropped']==f['generated'] and
                       f['sent']>=self.seen.count and f['generated']>=self.highest)
        return dict(run=self.run,rate_hz=self.rate,source=self.source,reason=self.reason,preflight=self.preflight,
                    unique_received=self.seen.count,highest_sequence=self.highest,
                    sequence_gaps_observed=self.highest-self.seen.count,duplicates=self.duplicates,
                    out_of_order=self.out_of_order,foreign_run_events=self.foreign,
                    board_clock_errors=self.clock_errors,lifecycle_errors=self.lifecycle_errors,
                    final_counts=f,final_counts_valid=valid,
                    generated_unreceived=f['generated']-self.seen.count if valid else None,
                    transport_unreceived=f['sent']-self.seen.count if valid else None,
                    board_interval_us=self.board.summary(),arrival_interval_us=self.arrival.summary())
