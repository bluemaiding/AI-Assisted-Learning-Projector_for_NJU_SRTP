"""Tk view only: UART I/O belongs to Connection, accounting belongs to Session."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import queue
import time
import tkinter as tk
from tkinter import ttk
from .cli import ports
from .demo import DemoSerial
from .session import Session
from .transport import Connection, real_serial
from .workflow import start_blocker

class App:
    def __init__(self,root,output,offline=False,port=None):
        self.root=root;self.output=Path(output);self.offline=offline
        self.session=None;self.connection=None;self.busy=False;self.closing=False
        self.jobs=ThreadPoolExecutor(max_workers=1,thread_name_prefix='bringup-ui-task')
        self.completions=queue.Queue();self.waiting={};self.last_stats=0
        self.path=deque(maxlen=2000);self.previous=None;self.last_frame=None
        self.root.title('ESP32-S3 · 无外设测试 / 模拟触控')
        self.root.geometry('1240x820');self.root.minsize(1080,730)
        self.root.configure(bg='#eef2f5')
        style=ttk.Style(root);style.theme_use('clam')
        style.configure('TFrame',background='#eef2f5')
        style.configure('TLabel',background='#eef2f5',font=('Microsoft YaHei UI',10))
        style.configure('TButton',font=('Microsoft YaHei UI',10),padding=(9,6))
        style.configure('Title.TLabel',font=('Microsoft YaHei UI',17,'bold'))
        frame=ttk.Frame(root,padding=16);frame.pack(fill='both',expand=True)
        top=ttk.Frame(frame);top.pack(fill='x')
        ttk.Label(top,text='ESP32-S3  /  板级自检与模拟事件',style='Title.TLabel').pack(side='left')
        banner='离线软件演示 · 不接硬件、不验证 PSRAM' if offline else 'COM 接口 · UART0 · 115200 · 不自动烧录'
        ttk.Label(top,text=banner,foreground='#ad4d06' if offline else '#28635d').pack(side='right')
        row=ttk.Frame(frame,padding=(0,12,0,4));row.pack(fill='x')
        ttk.Label(row,text='串口').pack(side='left')
        self.port=tk.StringVar(value=port or ('OFFLINE' if offline else ''))
        self.port_box=ttk.Combobox(row,textvariable=self.port,width=13,state='readonly');self.port_box.pack(side='left',padx=6)
        self.refresh_button=ttk.Button(row,text='刷新串口',command=self.refresh);self.refresh_button.pack(side='left')
        self.connect_button=ttk.Button(row,text='连接',command=self.connect);self.connect_button.pack(side='left',padx=6)
        self.disconnect_button=ttk.Button(row,text='断开',command=self.disconnect);self.disconnect_button.pack(side='left')
        self.buttons={}
        for label,op in (('查询设备','INFO'),('PSRAM 自检','SELFTEST'),('状态','STATUS'),('PING','PING')):
            b=ttk.Button(row,text=label,command=lambda op=op:self.send(op));b.pack(side='left',padx=(8,0));self.buttons[op]=b
        ttk.Button(row,text='保存结果',command=self.export).pack(side='right')
        row2=ttk.Frame(frame,padding=(0,4,0,8));row2.pack(fill='x')
        ttk.Label(row2,text='模拟模式').pack(side='left')
        self.mode=tk.StringVar(value='圆形拖动');self.mode_box=ttk.Combobox(row2,textvariable=self.mode,values=('点按循环','圆形拖动'),state='readonly',width=12)
        self.mode_box.pack(side='left',padx=6)
        ttk.Label(row2,text='频率 Hz').pack(side='left',padx=(12,0))
        self.rate=tk.StringVar(value='100');self.rate_box=ttk.Combobox(row2,textvariable=self.rate,values=('10','50','100'),state='readonly',width=6)
        self.rate_box.pack(side='left',padx=6)
        self.start_button=ttk.Button(row2,text='开始模拟',command=self.start);self.start_button.pack(side='left',padx=6)
        self.stop_button=ttk.Button(row2,text='停止',command=lambda:self.send('STOP'));self.stop_button.pack(side='left')
        ttk.Button(row2,text='清除轨迹',command=self.clear_path).pack(side='left',padx=8)
        self.state=tk.StringVar(value='未连接。先接开发板 COM 口；首次烧录需另行确认。')
        ttk.Label(frame,textvariable=self.state,foreground='#254b65',wraplength=1150).pack(fill='x',pady=(2,10))
        body=ttk.Frame(frame);body.pack(fill='both',expand=True)
        left=ttk.Frame(body);left.pack(side='left',fill='both',expand=True)
        ttk.Label(left,text='逻辑画布 1024 × 768 · 坐标不是毫米 · 轨迹只来自模拟事件').pack(anchor='w',pady=(0,6))
        self.canvas=tk.Canvas(left,bg='#102833',highlightthickness=0,width=720,height=540)
        self.canvas.pack(fill='both',expand=True);self.canvas.bind('<Configure>',lambda e:self.redraw())
        self.cursor=tk.StringVar(value='位置 —     状态：未按下')
        ttk.Label(left,textvariable=self.cursor).pack(anchor='w',pady=(6,0))
        right=ttk.Frame(body,padding=(14,0,0,0));right.pack(side='right',fill='y')
        ttk.Label(right,text='通信计数 / 约每秒更新').pack(anchor='w')
        self.statistics=tk.Text(right,width=43,height=17,font=('Consolas',10),relief='flat',bg='#ffffff',wrap='word')
        self.statistics.pack(fill='x',pady=(6,10))
        ttk.Label(right,text='设备响应 / 错误（可滚动）').pack(anchor='w')
        self.messages=tk.Text(right,width=43,height=13,font=('Microsoft YaHei UI',9),relief='flat',bg='#ffffff',wrap='word')
        scroll=ttk.Scrollbar(right,command=self.messages.yview);self.messages.configure(yscrollcommand=scroll.set)
        self.messages.pack(side='left',fill='both',expand=True,pady=(6,0));scroll.pack(side='right',fill='y',pady=(6,0))
        self.folder=tk.StringVar(value='结果：连接后自动创建 CSV / raw.bin；停止、保存或关闭时更新 JSON')
        ttk.Label(frame,textvariable=self.folder,wraplength=1160).pack(fill='x',pady=(12,0))
        self.refresh();self.root.protocol('WM_DELETE_WINDOW',self.shutdown);self.root.after(33,self.tick)

    def log(self,text):
        self.messages.configure(state='normal');self.messages.insert('end',str(text)+'\n\n')
        if int(self.messages.index('end-1c').split('.')[0])>350:self.messages.delete('1.0','100.0')
        self.messages.see('end');self.messages.configure(state='disabled')

    def background(self,work,done):
        self.busy=True
        future=self.jobs.submit(work)
        def completed(f):
            try:self.completions.put((done,f.result(),None))
            except Exception as exc:self.completions.put((done,None,exc))
        future.add_done_callback(completed)

    def refresh(self):
        found=[p for p,_ in ports()] if not self.offline else ['OFFLINE']
        self.port_box['values']=found
        if self.port.get() not in found:self.port.set(found[0] if found else '')

    def connect(self):
        if self.busy or (self.connection and self.connection.connected):return
        if not self.port.get():self.state.set('没有可用串口：请检查 COM 接口、USB 数据线及驱动。');return
        port=self.port.get()
        def work():
            if self.connection:self.connection.close()
            if self.session:self.session.close()
            s=Session(self.output,source='offline_test' if self.offline else 'hardware')
            c=Connection(s,DemoSerial if self.offline else real_serial)
            try:c.open(port)
            except Exception:s.close();raise
            return s,c
        def done(result):
            self.session,self.connection=result;self.waiting={};self.last_stats=0
            self.clear_path();self.state.set('已连接，正在主动 STOP → INFO。查询容量后请执行 PSRAM 自检。')
            self.folder.set('结果：'+str(self.session.directory));self.log('连接 '+port)
        self.background(work,done)

    def disconnect(self):
        if self.busy:return
        def work():
            if self.connection:self.connection.close()
            if self.session:self.session.close()
        self.background(work,lambda _:self.state.set('已断开，按下状态已清除；可手动重连。'))

    def send(self,op,*args):
        try:
            if not self.connection:raise RuntimeError('请先连接设备')
            rid=self.connection.send(op,*args);self.waiting[rid]=op
            self.state.set(f'{op} 请求 #{rid} 已排队，等待响应…')
        except Exception as exc:self.state.set(str(exc));self.log(exc)

    def start(self):
        self.send('START',int(self.rate.get()),'tap' if self.mode.get()=='点按循环' else 'drag')

    def export(self):
        if not self.session:self.state.set('尚未连接，没有结果可保存。');return
        if self.busy:return
        self.background(self.session.export,lambda path:(self.state.set('已保存：'+str(path)),self.log('保存 '+str(path))))

    def clear_path(self):
        self.path.clear();self.previous=None;self.last_frame=None
        self.canvas.delete('trail');self.canvas.delete('pointer')

    def transform(self,x,y):
        w=max(1,self.canvas.winfo_width());h=max(1,self.canvas.winfo_height())
        scale=min(w/1024,h/768)
        return (w-1024*scale)/2+x*scale,(h-768*scale)/2+y*scale

    def redraw(self):
        self.canvas.delete('all')
        for x in range(0,1025,128):self.canvas.create_line(*self.transform(x,0),*self.transform(x,768),fill='#213c47',tags='grid')
        for y in range(0,769,128):self.canvas.create_line(*self.transform(0,y),*self.transform(1024,y),fill='#213c47',tags='grid')
        self.canvas.create_rectangle(*self.transform(0,0),*self.transform(1023,767),outline='#587681',tags='grid')
        for segment in self.path:self.draw_segment(segment)
        if self.last_frame:self.pointer(self.last_frame)

    def draw_segment(self,segment):
        x1,y1,x2,y2=segment
        self.canvas.create_line(*self.transform(x1,y1),*self.transform(x2,y2),fill='#5ee3c4',width=2,tags='trail')

    def pointer(self,event):
        self.canvas.delete('pointer');x,y=self.transform(event.x,event.y)
        color='#ffcf70' if event.kind in (1,2) else '#8aabb8'
        self.canvas.create_oval(x-6,y-6,x+6,y+6,fill=color,outline='',tags='pointer')

    def visuals(self):
        if not self.session:return
        clear,frames,latest,pressed=self.session.take_visual()
        if clear:self.clear_path()
        for f in frames:
            if f.kind==2:self.previous=(f.x,f.y)
            elif f.kind in (1,3):
                if self.previous:
                    segment=(*self.previous,f.x,f.y);self.path.append(segment);self.draw_segment(segment)
                self.previous=(f.x,f.y) if f.kind==1 else None
            else:self.previous=None
        # Bound canvas objects independently of capture: all packets remain in CSV.
        items=self.canvas.find_withtag('trail')
        for item in items[:-2000]:self.canvas.delete(item)
        if latest:
            self.last_frame=latest;self.pointer(latest)
            self.cursor.set(f'位置 ({latest.x}, {latest.y})     状态：'+('按下 / 拖动' if pressed else '未按下')+f'     seq={latest.seq}')
        elif clear:self.cursor.set('位置 —     状态：未按下')

    def update_statistics(self):
        if not self.session:return
        snap=self.session.snapshot();runs=snap['runs'];run=runs[-1] if runs else None
        lines=['来源：'+('硬件串口 / 模拟触控' if not self.offline else '离线软件 · 非硬件验证'),
               f"收字节 {snap['bytes_received']}   解析错误 {snap['parse_errors']}",
               f"启动杂讯 {snap['noise_lines']}   未归属事件 {snap['orphan_events']}"]
        if run:
            final=run['final_counts'] or {}
            lines += [f"run {run['run']} / {run['rate_hz']} Hz",f"唯一包 {run['unique_received']}  序号缺口 {run['sequence_gaps_observed']}",
                      f"重复 {run['duplicates']}   乱序 {run['out_of_order']}",
                      f"板端丢弃 {final.get('tx_dropped','等待 STOP')}",f"漏过周期 {final.get('missed_periods','等待 STOP')}",
                      f"最大调度迟到 {final.get('lateness_max_us','—')} us",
                      f"最终通信未收 {run['transport_unreceived']}（None=未知）",
                      f"生命周期错误 {run['lifecycle_errors']}"]
            def fmt(v):return '—' if v is None else f'{v/1000:.3f}'
            for label,key in (('板时间间隔','board_interval_us'),('PC 接收间隔','arrival_interval_us')):
                t=run[key];lines.append(f"{label} ms\n  平均 {fmt(t['mean'])}  p95 {fmt(t['p95'])}  最大 {fmt(t['max'])}")
        if snap['ping_rtt_ms']:lines.append(f"最近 PING 往返 {snap['ping_rtt_ms'][-1]:.3f} ms")
        lines.append(f"光标合并 {snap['display_sampled_out']} / 绘图队列溢出 {snap['display_queue_overflow']}")
        self.statistics.configure(state='normal');self.statistics.delete('1.0','end');self.statistics.insert('1.0','\n'.join(lines));self.statistics.configure(state='disabled')
        with self.session.lock:
            logs=list(self.session.messages);self.session.messages.clear()
        for msg in logs:self.log(msg)
        if self.connection and self.connection.error:self.state.set('连接中断：'+self.connection.error+'；请手动重连。')

    def tick(self):
        while True:
            try:done,result,error=self.completions.get_nowait()
            except queue.Empty:break
            self.busy=False
            if error:self.state.set('操作失败：'+str(error));self.log(error)
            else:done(result)
        if self.closing:
            self.root.after(33,self.tick);return
        if self.connection:
            for rid,op in list(self.waiting.items()):
                with self.connection.lock:p=self.connection.pending.get(rid)
                if p and p.done.is_set():
                    self.waiting.pop(rid)
                    if p.error:self.state.set(f'{op} 失败：{p.error}');self.log(p.error)
                    else:
                        self.state.set(f'{op} 已响应。'+('第一关通过，可开始模拟事件。' if op=='SELFTEST' and p.response.data.get('ok') is True else ''))
                        if op=='STOP' and self.session:self.export()
        connected=bool(self.connection and self.connection.connected)
        active=False
        if self.session:
            with self.session.lock:active=self.session.active is not None
        def state(button,enabled):button.configure(state='normal' if enabled else 'disabled')
        state(self.connect_button,not connected and not self.busy)
        state(self.disconnect_button,connected and not self.busy)
        state(self.refresh_button,not connected and not self.busy)
        self.port_box.configure(state='disabled' if connected or self.busy else 'readonly')
        for op,button in self.buttons.items():state(button,connected and not self.busy and (op!='SELFTEST' or not active))
        state(self.start_button,connected and not self.busy and self.session is not None and start_blocker(self.session) is None)
        state(self.stop_button,connected and not self.busy)
        for combo in (self.rate_box,self.mode_box):combo.configure(state='disabled' if active else 'readonly')
        self.visuals()
        if time.monotonic()-self.last_stats>=1:self.update_statistics();self.last_stats=time.monotonic()
        self.root.after(33,self.tick)

    def shutdown(self):
        if self.closing:return
        self.closing=True;self.state.set('正在停止设备并保存结果…')
        def work():
            if self.connection:self.connection.close()
            if self.session:self.session.close()
        def when_idle():
            if self.busy:self.root.after(50,when_idle);return
            future=self.jobs.submit(work)
            def finish():
                if not future.done():self.root.after(50,finish);return
                try:future.result()
                except Exception as exc:self.log('关闭失败：'+str(exc))
                self.jobs.shutdown(wait=False);self.root.destroy()
            self.root.after(50,finish)
        self.root.after(50,when_idle)


def launch(output,offline=False,port=None):
    root=tk.Tk();App(root,output,offline,port);root.mainloop()
