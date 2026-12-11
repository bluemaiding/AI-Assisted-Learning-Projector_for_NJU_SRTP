"""唯一日常入口：选图、自动框纸、保存结果；--headless 可复现同一流程。"""
import argparse
import os
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import cv2
from PIL import Image, ImageTk

from pipeline import STATUS, image_files, load_run, read_image, run_batch, source_for

ROOT = Path(__file__).resolve().parent.parent


class App:
    def __init__(self, root, *, output_root=None, autostart=True):
        self.root = root
        self.output_root = Path(output_root or ROOT/'检测结果')
        self.items = []
        self.index = -1
        self.report_path = None
        self.preview = self.photo = None
        self.busy = self.closed = False
        self.cancel = threading.Event()
        self.events = queue.Queue()
        self.worker = None
        self.after_id = None
        root.title('纸张检测 · 选图 → 自动框纸 → 保存结果')
        root.geometry('1180x820'); root.minsize(900,650)
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.bind('<Destroy>', self._destroyed, add='+')
        self.status = tk.StringVar(value='把新照片放入“待测图片”，再点击“检测待测图片”；也可以选择任意图片。')
        self.detail = tk.StringVar(value='只输出图片中的纸张候选框，不测量厘米、毫米，不保证候选正确。')
        self.show_overlay = tk.BooleanVar(value=True)
        style = ttk.Style(root); style.theme_use('clam')
        style.configure('TButton',font=('Microsoft YaHei UI',10),padding=7)
        style.configure('TLabel',font=('Microsoft YaHei UI',10))
        main=ttk.Frame(root,padding=14); main.pack(fill='both',expand=True)
        ttk.Label(main,text='纸张检测',font=('Microsoft YaHei UI',19,'bold')).pack(anchor='w')
        ttk.Label(main,text='新照片只放「待测图片」 · 框图自动存「检测结果」 · 不需要手选四角').pack(anchor='w',pady=(4,10))
        controls=ttk.Frame(main); controls.pack(fill='x')
        self.inbox_button=ttk.Button(controls,text='检测待测图片',command=self.load_inbox)
        self.inbox_button.pack(side='left')
        self.load_button=ttk.Button(controls,text='选择其他图片',command=self.choose)
        self.load_button.pack(side='left',padx=7)
        self.open_button=ttk.Button(controls,text='查看已保存结果',command=self.open_report)
        self.open_button.pack(side='left')
        ttk.Button(controls,text='打开图片文件夹',command=lambda:self.open_folder(ROOT/'待测图片')).pack(side='left',padx=7)
        ttk.Button(controls,text='打开结果文件夹',command=self.open_results).pack(side='left')
        ttk.Label(main,textvariable=self.status,wraplength=1100).pack(anchor='w',pady=(10,8))
        body=ttk.Frame(main); body.pack(fill='both',expand=True)
        sidebar=ttk.Frame(body,width=270); sidebar.pack(side='left',fill='y',padx=(0,12))
        ttk.Label(sidebar,text='本批图片（返回候选 ≠ 检测正确）').pack(anchor='w',pady=(0,6))
        self.listbox=tk.Listbox(sidebar,width=32,font=('Microsoft YaHei UI',10),exportselection=False)
        self.listbox.pack(fill='both',expand=True)
        self.listbox.bind('<<ListboxSelect>>',self._select)
        panel=ttk.Frame(body); panel.pack(side='left',fill='both',expand=True)
        self.canvas=tk.Canvas(panel,bg='#e9edf2',highlightthickness=0)
        self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Configure>',lambda e:self.draw())
        self.canvas.create_text(300,160,text='选择图片后，这里显示原图和橙色候选框',fill='#46566b')
        nav=ttk.Frame(main); nav.pack(fill='x',pady=(10,6))
        ttk.Button(nav,text='上一张',command=lambda:self.navigate(-1)).pack(side='left')
        ttk.Button(nav,text='下一张',command=lambda:self.navigate(1)).pack(side='left',padx=7)
        ttk.Checkbutton(nav,text='显示自动框（取消勾选看原图）',variable=self.show_overlay,
                        command=lambda:self.show_index(self.index)).pack(side='left',padx=10)
        ttk.Label(main,textvariable=self.detail,wraplength=1100,justify='left').pack(anchor='w')
        self._schedule()
        if autostart:
            # 默认操作就是读取固定投递文件夹，无需用户理解批次/标注工具。
            self.load_inbox()

    def _schedule(self):
        if not self.closed:
            self.after_id=self.root.after(80,self.poll)

    def _destroyed(self,event):
        if event.widget is self.root:
            self._shutdown()

    def _shutdown(self):
        self.closed=True; self.cancel.set()
        if self.after_id:
            try: self.root.after_cancel(self.after_id)
            except tk.TclError: pass
            self.after_id=None

    def close(self):
        self._shutdown()
        self.root.destroy()

    def open_folder(self,path):
        path=Path(path)
        if not path.is_dir():
            messagebox.showinfo('尚无文件夹','先运行一次检测，结果文件夹会自动创建。',parent=self.root)
            return
        os.startfile(str(path))

    def open_results(self):
        self.open_folder(self.report_path.parent if self.report_path else self.output_root)

    def choose(self):
        paths=filedialog.askopenfilenames(parent=self.root,title='选择原照片，可多选',
                initialdir=ROOT/'待测图片',filetypes=[('图片','*.jpg *.jpeg *.png *.bmp *.webp *.tif *.tiff')])
        if paths: self.start(paths)

    def load_inbox(self):
        folder=ROOT/'待测图片'
        paths=image_files(folder) if folder.is_dir() else []
        if paths: self.start(paths)
        else: self.status.set(f'待测图片为空。请把原照片放入：{folder}')

    def start(self,paths):
        if self.busy or self.closed: return
        self.busy=True; self.cancel.clear()
        self.items=[]; self.index=-1; self.preview=self.photo=None; self.listbox.delete(0,'end'); self.draw()
        self.detail.set('正在检测；每张原图都保留，未检出和错误也会保存记录。')
        self.status.set(f'正在检测 {len(paths)} 张图片，请稍候……')
        for button in (self.load_button,self.inbox_button,self.open_button): button.configure(state='disabled')
        def work():
            try:
                report=run_batch(paths,self.output_root,cancel=self.cancel,
                                 progress=lambda i,n,item:self.events.put(('progress',i,n,item)))
                self.events.put(('done',report))
            except Exception as error:
                self.events.put(('error',str(error)))
        self.worker=threading.Thread(target=work,daemon=True); self.worker.start()

    def poll(self):
        self.after_id=None
        if self.closed: return
        try:
            while True:
                event=self.events.get_nowait()
                if event[0]=='progress':
                    _,i,n,item=event
                    self.status.set(f'{i}/{n}：{Path(item["source"]).name} · {STATUS.get(item["status"],item["status"])}')
                else:
                    self.busy=False
                    for button in (self.load_button,self.inbox_button,self.open_button): button.configure(state='normal')
                    if event[0]=='done': self.set_report(event[1])
                    else: self.status.set('操作失败：'+event[1])
        except queue.Empty: pass
        self._schedule()

    def open_report(self):
        path=filedialog.askopenfilename(parent=self.root,title='选择检测结果中的 result.json',
                                       initialdir=self.output_root,filetypes=[('检测记录','*.json')])
        if path:
            try: self.set_report(path)
            except (OSError,ValueError,KeyError) as error: self.status.set('无法打开结果：'+str(error))

    def set_report(self,path):
        payload=load_run(path)
        self.report_path=Path(path).resolve(); self.items=payload['items']; self.listbox.delete(0,'end')
        for i,item in enumerate(self.items,1):
            label='错误' if item['status']=='error' else '未检出' if item['quad_image_px'] is None else '需检查' if item['status']=='partial_page_needs_review' else '候选'
            self.listbox.insert('end',f'{i:02d} [{label}] {Path(item["source"]).name}')
        prefix='已保存' if payload['complete'] else '批次未完成，已保存部分记录'
        self.status.set(f'{prefix} {len(self.items)}/{payload["total"]} 张；候选数量不是正确率。结果：{self.report_path.parent.name}')
        if self.items: self.show_index(0)
        else:
            self.index=-1; self.preview=self.photo=None; self.draw(); self.detail.set('没有已完成的图片。')

    def _select(self,event):
        selection=self.listbox.curselection()
        if selection and selection[0]!=self.index: self.show_index(selection[0])

    def navigate(self,step):
        index=self.index+step
        if 0<=index<len(self.items): self.show_index(index); return True
        return False

    def show_index(self,index):
        if not 0<=index<len(self.items): return
        self.index=index; self.preview=self.photo=None; self.draw()
        item=self.items[index]
        self.listbox.selection_clear(0,'end'); self.listbox.selection_set(index); self.listbox.see(index)
        try:
            source=source_for(item,self.report_path)
            shown=source
            if self.show_overlay.get() and item.get('overlay'):
                shown=(self.report_path.parent/item['overlay']).resolve()
                if shown.parent!=self.report_path.parent: raise ValueError('框图路径不属于本批结果')
            array=read_image(shown)
            self.preview=Image.fromarray(cv2.cvtColor(array,cv2.COLOR_BGR2RGB))
            self.draw()
            status=STATUS.get(item['status'],item['status'])
            if item['status']=='error': status+='：'+item.get('error','未知错误')
            corners=item.get('quad_image_px')
            coord='；四角像素：'+' '.join(f'{i}:({x:.0f},{y:.0f})' for i,(x,y) in enumerate(corners,1)) if corners is not None else ''
            self.detail.set(f'{index+1}/{len(self.items)} · {source.name}\n{status}{coord}\n这里只显示图片范围，不是纸的实际长宽；未检出时不强行补框。')
        except (OSError,ValueError,KeyError,TypeError) as error:
            self.detail.set('无法显示：'+str(error)); self.preview=self.photo=None; self.draw()

    def draw(self):
        self.canvas.delete('all')
        if self.preview is None:
            self.canvas.create_text(max(1,self.canvas.winfo_width())/2,max(1,self.canvas.winfo_height())/2,
                    text='等待检测结果；未检出时不会编造纸框',fill='#46566b',font=('Microsoft YaHei UI',12))
            return
        size=(max(1,self.canvas.winfo_width()-16),max(1,self.canvas.winfo_height()-16))
        image=self.preview.copy(); image.thumbnail(size,Image.Resampling.LANCZOS)
        self.photo=ImageTk.PhotoImage(image)
        self.canvas.create_image(self.canvas.winfo_width()/2,self.canvas.winfo_height()/2,image=self.photo)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('images',nargs='*',type=Path)
    parser.add_argument('--headless',action='store_true',help='只生成框图与 result.json，不打开窗口')
    parser.add_argument('--input-dir',type=Path,default=ROOT/'待测图片')
    parser.add_argument('--output',type=Path,default=ROOT/'检测结果')
    parser.add_argument('--report',type=Path,help='打开本入口已生成的 result.json，不重新检测')
    args=parser.parse_args()
    try:
        if args.headless:
            if args.report: raise ValueError('--report 仅用于图形回看')
            path=run_batch(args.images or image_files(args.input_dir),args.output,
                           progress=lambda i,n,item:print(f'{i}/{n}: {Path(item["source"]).name}: {item["status"]}',flush=True))
            print(path)
            return int(any(x['status']=='error' for x in load_run(path)['items']))
        root=tk.Tk(); app=App(root,output_root=args.output,autostart=False)
        if args.report: app.set_report(args.report)
        elif args.images: app.start(args.images)
        else:
            sources=image_files(args.input_dir) if args.input_dir.is_dir() else []
            if sources: app.start(sources)
        root.mainloop()
        return 0
    except (OSError,ValueError,KeyError,tk.TclError) as error:
        print(f'无法运行纸张检测：{error}',file=sys.stderr)
        return 1


if __name__=='__main__': raise SystemExit(main())
