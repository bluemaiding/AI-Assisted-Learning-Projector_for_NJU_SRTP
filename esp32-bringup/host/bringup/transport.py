"""The only owner of the serial handle; UI never reads/writes the port directly."""
from collections import OrderedDict
from dataclasses import dataclass,field
import queue
import threading
import time
import serial
from .workflow import start_blocker
from .protocol import command,Response


def real_serial(port):
    # Set modem-control states BEFORE opening, reducing incidental auto-reset.
    # Some USB bridges still pulse them on open: INFO is explicitly requested.
    ser=serial.Serial(port=None,baudrate=115200,timeout=.03,write_timeout=.5)
    ser.dtr=False;ser.rts=False;ser.port=port
    ser.open()
    return ser

@dataclass
class Pending:
    rid:int
    name:str
    wire:bytes
    created:float=field(default_factory=time.monotonic)
    sent_ns:int=0
    done:threading.Event=field(default_factory=threading.Event)
    response:object=None
    error:str=''

class Connection:
    def __init__(self,session,serial_factory=real_serial):
        self.session=session;self.factory=serial_factory;self.ser=None;self.thread=None
        self.halt=threading.Event();self.outgoing=queue.Queue(maxsize=16)
        self.lock=threading.RLock();self.pending=OrderedDict();self.counter=0
        self.error='';self.last_data=time.monotonic();self.handshake=False
    @property
    def connected(self):
        return self.thread is not None and self.thread.is_alive() and not self.halt.is_set()
    def open(self,port):
        if self.connected:raise RuntimeError('Already connected')
        self.ser=self.factory(port);self.halt.clear();self.last_data=time.monotonic()
        self.thread=threading.Thread(target=self._worker,name='bringup-serial',daemon=True)
        self.thread.start()
        # Stop a previously running firmware before requesting slow diagnostic output.
        self.send('STOP');self.send('INFO')
    def send(self,name,*args):
        if not self.connected:raise RuntimeError('设备未连接')
        if name=='START':
            reason=start_blocker(self.session)
            if reason:raise RuntimeError(reason)
        with self.lock:
            if len(self.pending)>=256:
                for key in list(self.pending):
                    if self.pending[key].done.is_set():self.pending.pop(key)
                    if len(self.pending)<128:break
            self.counter+=1
            p=Pending(self.counter,name,command(self.counter,name,*args))
            self.pending[p.rid]=p
            try:self.outgoing.put_nowait(p)
            except queue.Full:
                p.error='待处理命令过多，请等待响应';p.done.set()
                raise RuntimeError(p.error)
            return p.rid
    def reply_for(self,rid,timeout=5):
        with self.lock:p=self.pending[rid]
        if not p.done.wait(timeout):raise TimeoutError(f'{p.name} 未响应：检查烧录、COM 口及串口占用')
        if p.error:raise RuntimeError(p.error)
        return p.response
    def request(self,name,*args,timeout=5):
        return self.reply_for(self.send(name,*args),timeout)
    def _worker(self):
        current=None
        try:
            while not self.halt.is_set():
                if current is None:
                    try:current=self.outgoing.get_nowait()
                    except queue.Empty:pass
                    if current and current.name=='START':
                        reason=start_blocker(self.session)
                        if reason:
                            current.error=reason;current.done.set();current=None
                    if current:
                        current.sent_ns=time.perf_counter_ns()
                        if self.ser.write(current.wire)!=len(current.wire):
                            raise RuntimeError('串口命令未完整写入')
                raw=self.ser.read(min(max(self.ser.in_waiting,1),4096))
                if raw:
                    received=time.perf_counter_ns();self.last_data=time.monotonic()
                    frames=self.session.ingest(raw,received)
                    for f in frames:
                        if not isinstance(f,Response):continue
                        if f.kind=='BOOT':
                            self.handshake=False
                            # Board restarted: do not let a queued START bypass self-test.
                            if current:
                                current.error='设备已复位，请重新查询信息并自检';current.done.set();current=None
                            while True:
                                try:p=self.outgoing.get_nowait()
                                except queue.Empty:break
                                p.error='设备复位，命令已取消';p.done.set()
                            self.send('INFO')
                        if current and f.request_id==current.rid:
                            current.response=f
                            if f.kind=='ERROR':current.error=f.data.get('error','device error')
                            elif f.kind!=('PONG' if current.name=='PING' else current.name):
                                current.error='响应类型与命令不匹配：'+f.kind
                            if f.kind=='INFO':self.handshake=True
                            if current.name=='PING' and f.kind=='PONG':
                                with self.session.lock:
                                    self.session.rtt.append((received-current.sent_ns)/1e6)
                                    del self.session.rtt[:-1000]
                            current.done.set();current=None
                if current and time.perf_counter_ns()-current.sent_ns>5_000_000_000:
                    current.error='命令超时，请检查固件是否烧录、COM 接口及串口占用'
                    current.done.set();self.session.note(current.error);current=None
                if self.session.active and time.monotonic()-self.last_data>3:
                    self.session.interrupt('data_timeout')
                    self.session.note('超过 3 秒没有数据：运行已中断，未获最终计数，不能判定通过')
        except Exception as exc:
            self.error=str(exc);self.session.note('连接中断：'+self.error)
            self.session.interrupt('connection_error')
        finally:
            self.halt.set()
            with self.lock:
                for p in self.pending.values():
                    if not p.done.is_set():p.error=self.error or '连接已关闭';p.done.set()
            if self.ser:self.ser.close()
    def close(self):
        if self.connected:
            try:self.request('STOP',timeout=1.5)
            except (RuntimeError,TimeoutError):pass
        self.halt.set()
        if self.thread and self.thread is not threading.current_thread():self.thread.join(timeout=2)
        self.session.interrupt('disconnected')
