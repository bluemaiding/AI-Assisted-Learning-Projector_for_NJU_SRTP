"""唯一日常入口：选图、自动框纸、保存结果；--headless 可复现同一流程。"""
import argparse
import json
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
from selection import PaperSelection
from selection_view import ImagePanel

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
        self.selection = None
        self.roi_start = self.roi_preview = None
        self.selection_generation = 0
        self.last_selection_output = None
        self.selection_saving = False
        self.selection_output_root = self.output_root/'选区'
        root.title('纸张检测 · 自动找纸 → 展开 → 框题回贴')
        root.geometry(f'{min(1320,root.winfo_screenwidth()-60)}x{min(860,root.winfo_screenheight()-80)}')
        root.minsize(1000,650)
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
        ttk.Label(main,text='① 检测照片并检查橙框 → ② 点“展开并框题” → ③ 在展开图拖框，保存裁图与回贴图').pack(anchor='w',pady=(4,10))
        controls=ttk.Frame(main); controls.pack(fill='x')
        self.inbox_button=ttk.Button(controls,text='检测待测图片',command=self.load_inbox)
        self.inbox_button.pack(side='left')
        self.load_button=ttk.Button(controls,text='选择其他图片',command=self.choose)
        self.load_button.pack(side='left',padx=7)
        self.open_button=ttk.Button(controls,text='查看已保存结果／选区',command=self.open_report)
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
        self.tabs=ttk.Notebook(panel); self.tabs.pack(fill='both',expand=True)
        self.detect_frame=ttk.Frame(self.tabs)
        self.page_frame=ttk.Frame(self.tabs)
        self.tabs.add(self.detect_frame,text='① 检测结果：橙框是候选')
        self.tabs.add(self.page_frame,text='② 展开与框题：绿色是选区')
        self.canvas=tk.Canvas(self.detect_frame,bg='#e9edf2',highlightthickness=0)
        self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Configure>',lambda e:self.draw())
        self.canvas.create_text(300,160,text='选择图片后，这里显示原图和橙色候选框',fill='#46566b')
        self._build_selection_view()
        nav=ttk.Frame(main); nav.pack(fill='x',pady=(10,6))
        ttk.Button(nav,text='上一张',command=lambda:self.navigate(-1)).pack(side='left')
        ttk.Button(nav,text='下一张',command=lambda:self.navigate(1)).pack(side='left',padx=7)
        ttk.Checkbutton(nav,text='显示自动框（取消勾选看原图）',variable=self.show_overlay,
                        command=lambda:self.show_index(self.index,preserve_selection=True)).pack(side='left',padx=10)
        self.prepare_button=ttk.Button(nav,text='展开并框题',command=self.prepare_selection,state='disabled')
        self.prepare_button.pack(side='left',padx=8)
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
        if self.busy or self.closed or self.selection_saving: return
        self._reset_selection()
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
        self._selection_controls()

    def poll(self):
        self.after_id=None
        if self.closed: return
        try:
            while True:
                event=self.events.get_nowait()
                if event[0]=='progress':
                    _,i,n,item=event
                    self.status.set(f'{i}/{n}：{Path(item["source"]).name} · {STATUS.get(item["status"],item["status"])}')
                elif event[0]=='selection_saved':
                    _,generation,output,error=event
                    if generation!=self.selection_generation: continue
                    self.selection_saving=False
                    if error:
                        self._reset_selection()
                        self.status.set('保存选区失败，已清除当前映射：'+error)
                    else:
                        self._selection_saved(output)
                    self._selection_controls()
                else:
                    self.busy=False
                    for button in (self.load_button,self.inbox_button,self.open_button): button.configure(state='normal')
                    if event[0]=='done': self.set_report(event[1])
                    else: self.status.set('操作失败：'+event[1])
        except queue.Empty: pass
        self._schedule()

    def open_report(self):
        path=filedialog.askopenfilename(parent=self.root,title='选择 result.json 或选区目录中的 selection.json',
                                       initialdir=self.output_root,filetypes=[('检测记录','*.json')])
        if path:
            try: self.load_document(path)
            except (OSError,ValueError,KeyError,TypeError) as error: self.status.set('无法打开结果：'+str(error))

    def set_report(self,path):
        payload=load_run(path)
        self._reset_selection()
        self.report_path=Path(path).resolve(); self.items=payload['items']; self.listbox.delete(0,'end')
        for i,item in enumerate(self.items,1):
            label='错误' if item['status']=='error' else '未检出' if item['quad_image_px'] is None else '需检查' if item['status']=='partial_page_needs_review' else '候选'
            self.listbox.insert('end',f'{i:02d} [{label}] {Path(item["source"]).name}')
        prefix='已保存' if payload['complete'] else '批次未完成，已保存部分记录'
        self.status.set(f'{prefix} {len(self.items)}/{payload["total"]} 张；候选数量不是正确率。结果：{self.report_path.parent.name}')
        if self.items: self.show_index(0)
        else:
            self.index=-1; self.preview=self.photo=None; self.draw(); self.detail.set('没有已完成的图片。')
            self._selection_controls()

    def _select(self,event):
        selection=self.listbox.curselection()
        if selection and selection[0]!=self.index: self.show_index(selection[0])

    def navigate(self,step):
        if self.selection_saving: return False
        index=self.index+step
        if 0<=index<len(self.items): self.show_index(index); return True
        return False

    def show_index(self,index,*,preserve_selection=False):
        if not 0<=index<len(self.items): return
        if self.selection_saving and not preserve_selection: return
        if not preserve_selection or index!=self.index:
            self._reset_selection()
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
            self._selection_controls()
        except (OSError,ValueError,KeyError,TypeError) as error:
            self._reset_selection()
            self.detail.set('无法显示：'+str(error)); self.preview=self.photo=None; self.draw()
            self._selection_controls()

    def _build_selection_view(self):
        """框题留在同一窗口的第二页；两侧标题解释清楚原图与展开图的区别。"""
        panes=ttk.Frame(self.page_frame); panes.pack(fill='both',expand=True)
        panes.columnconfigure((0,1),weight=1,uniform='selection'); panes.rowconfigure(1,weight=1)
        self.page_heading=tk.StringVar(value='展开纸面：在这里按住左键拖框')
        ttk.Label(panes,text='原照片：绿色为选区回贴（不是实际投影）',wraplength=420).grid(row=0,column=0,sticky='w',pady=5)
        ttk.Label(panes,textvariable=self.page_heading,wraplength=420).grid(row=0,column=1,sticky='w',pady=5)
        self.source_canvas=ImagePanel(panes,self.paint_source)
        self.page_canvas=ImagePanel(panes,self.paint_page)
        self.source_canvas.grid(row=1,column=0,sticky='nsew',padx=(0,5))
        self.page_canvas.grid(row=1,column=1,sticky='nsew',padx=(5,0))
        self.page_canvas.bind('<ButtonPress-1>',self.roi_press)
        self.page_canvas.bind('<B1-Motion>',self.roi_motion)
        self.page_canvas.bind('<ButtonRelease-1>',self.roi_release)
        self.page_canvas.bind('<Escape>',lambda e:self.clear_selection())
        actions=ttk.Frame(self.page_frame); actions.pack(fill='x',pady=7)
        self.rotate_button=ttk.Button(actions,text='顺时针旋转90°（清选区）',command=self.rotate_selection,state='disabled')
        self.rotate_button.pack(side='left')
        self.clear_selection_button=ttk.Button(actions,text='清除选区 / Esc',command=self.clear_selection,state='disabled')
        self.clear_selection_button.pack(side='left',padx=5)
        self.save_selection_button=ttk.Button(actions,text='保存裁图与回贴图',command=lambda:self.save_selection(background=True),state='disabled')
        self.save_selection_button.pack(side='left')
        self.selection_folder_button=ttk.Button(actions,text='打开最近保存',command=self.open_selection_output,state='disabled')
        self.selection_folder_button.pack(side='left',padx=5)
        ttk.Label(self.page_frame,text='展开比例仅供选区，不默认 A4；方向不对先旋转。绿色选区可重画；换图会清除未保存选区。',
                  wraplength=960).pack(anchor='w',pady=(0,5))
        self.tabs.tab(self.page_frame,state='disabled')

    def _reset_selection(self):
        self.selection_generation+=1
        self.selection=None; self.roi_start=self.roi_preview=None
        self.last_selection_output=None; self.selection_saving=False
        self.source_canvas.set_image(None); self.page_canvas.set_image(None)
        self.tabs.select(self.detect_frame); self.tabs.tab(self.page_frame,state='disabled')
        self._selection_controls()

    def _selection_controls(self):
        if not hasattr(self,'prepare_button'): return
        item=self.items[self.index] if 0<=self.index<len(self.items) else {}
        candidate=(self.preview is not None and item.get('is_full_page_candidate')
                   and item.get('status')=='candidate_not_semantic_orientation')
        ready=self.selection is not None and not self.selection_saving
        self.prepare_button.configure(state='normal' if not self.busy and not self.selection_saving
                                      and (candidate or ready) else 'disabled')
        for button in (self.rotate_button,self.clear_selection_button):
            button.configure(state='normal' if ready else 'disabled')
        self.save_selection_button.configure(state='normal' if ready and self.selection.roi is not None else 'disabled')
        self.selection_folder_button.configure(state='normal' if self.last_selection_output else 'disabled')
        self.listbox.configure(state='disabled' if self.selection_saving else 'normal')
        if not self.busy:
            for button in (self.load_button,self.inbox_button,self.open_button):
                button.configure(state='disabled' if self.selection_saving else 'normal')

    def prepare_selection(self):
        if self.busy or self.selection_saving: return False
        if self.selection is not None:
            self.tabs.select(self.page_frame)
            return True
        if not 0<=self.index<len(self.items): return False
        try:
            model=PaperSelection.from_detection(self.items[self.index],self.report_path)
        except (OSError,ValueError,KeyError,TypeError) as error:
            self._reset_selection(); self.status.set('不能展开：'+str(error)); return False
        self.selection=model
        self.selection_output_root=self.report_path.parent/'选区'
        self._show_selection()
        self.status.set('请先检查展开图是否确实是纸面，再在右图拖框；左图同步回贴。此处不连接云端或投影仪。')
        return True

    def _show_selection(self):
        self.roi_start=self.roi_preview=None
        self.tabs.tab(self.page_frame,state='normal'); self.tabs.select(self.page_frame)
        self.source_canvas.set_image(self.selection.image)
        self.page_canvas.set_image(self.selection.rectified)
        w,h=self.selection.mapping.page_size
        self.page_heading.set(f'展开纸面 {w}×{h} px：在这里按住左键拖框')
        self.refresh_annotations()

    def paint_source(self):
        self.source_canvas.delete('annotation')
        if self.selection is None: return
        self.source_canvas.polygon(self.selection.mapping.quad,outline='#f27a12',width=2)
        points=self._page_roi_points()
        if points is not None:
            self.source_canvas.polygon(self.selection.mapping.to_image(points),outline='#159239',width=3)

    def paint_page(self):
        self.page_canvas.delete('annotation')
        points=self._page_roi_points()
        if points is not None: self.page_canvas.polygon(points,outline='#159239',width=3)

    def _page_roi_points(self):
        if self.selection is None: return None
        box=self.roi_preview if self.roi_preview is not None else self.selection.roi
        if box is None: return None
        try: return self.selection.mapping.roi_points(box)
        except ValueError: return None  # 鼠标刚按下的零面积框还不是有效选区。

    def refresh_annotations(self):
        self.paint_source(); self.paint_page(); self._selection_controls()

    def roi_press(self,event):
        if self.selection is None or self.selection_saving or self.page_canvas.transform is None: return
        point=self.page_canvas.transform.to_image((event.x,event.y))
        if point is None: return  # 留白区不能启动框选。
        self.page_canvas.focus_set()
        self.selection.clear_roi(); self.roi_start=point; self.roi_preview=None
        self.refresh_annotations()

    def roi_motion(self,event):
        if self.roi_start is None or self.selection is None or self.selection_saving: return
        point=self.page_canvas.transform.to_image((event.x,event.y),clamp=True)
        self.roi_preview=(*self.roi_start,*point)
        self.refresh_annotations()

    def roi_release(self,event):
        if self.roi_start is None or self.selection is None or self.selection_saving: return
        point=self.page_canvas.transform.to_image((event.x,event.y),clamp=True)
        box=(*self.roi_start,*point)
        self.roi_start=self.roi_preview=None
        try:
            self.selection.set_roi(box,source='mouse_on_rectified_page')
            self.status.set('绿色是本次选区；左侧核对回贴位置，满意后点“保存裁图与回贴图”。')
        except ValueError as error:
            self.selection.clear_roi(); self.status.set('选区未建立：'+str(error))
        self.refresh_annotations()

    def clear_selection(self):
        if self.selection is None or self.selection_saving: return
        self.roi_start=self.roi_preview=None; self.selection.clear_roi()
        self.refresh_annotations(); self.status.set('已清除选区；在右侧展开纸面重新拖框。')

    def rotate_selection(self):
        if self.selection is None or self.selection_saving: return
        self.selection.rotate_clockwise(); self._show_selection()
        self.status.set('展开纸面已顺时针旋转90°，旧选区已清除；请重新框题。')

    def _selection_saved(self,output):
        self.last_selection_output=Path(output)
        self.status.set(f'已保存裁图、展开图、原图回贴与 selection.json：{output}')
        self._selection_controls()

    def save_selection(self,*,background=False):
        if self.selection is None or self.selection.roi is None or self.selection_saving:
            self.status.set('请先在右侧展开纸面拖动框选题目。'); return None
        model=self.selection
        if not background:
            try:
                output=model.export(self.selection_output_root)
            except (OSError,ValueError) as error:
                self._reset_selection(); self.status.set('保存选区失败，已清除当前映射：'+str(error)); return None
            self._selection_saved(output)
            return output
        # PNG 编码与磁盘写入放后台；工作线程只回传数据，不操作 Tk。
        generation=self.selection_generation; target=self.selection_output_root
        self.selection_saving=True; self._selection_controls()
        self.status.set('正在保存，完成前暂不切换图片或修改选区……')
        def work():
            try: output,error=model.export(target),None
            except Exception as exc: output,error=None,f'{type(exc).__name__}: {exc}'
            self.events.put(('selection_saved',generation,output,error))
        self.worker=threading.Thread(target=work,daemon=True); self.worker.start()
        return None

    def open_selection_output(self):
        if self.last_selection_output: self.open_folder(self.last_selection_output)

    def load_document(self,path):
        if self.selection_saving: return
        payload=json.loads(Path(path).read_text(encoding='utf-8'))
        if payload.get('schema')!='paper-selection/1':
            self.set_report(path); return
        try: model=PaperSelection.load(path)
        except (OSError,ValueError,KeyError,TypeError):
            self._reset_selection(); raise
        self._reset_selection()
        self.items=[]; self.index=-1; self.report_path=None; self.listbox.delete(0,'end')
        self.selection=model; self.selection_output_root=Path(path).resolve().parent.parent
        self.preview=Image.fromarray(cv2.cvtColor(model.image,cv2.COLOR_BGR2RGB)); self.draw()
        self.last_selection_output=Path(path).resolve().parent
        self._show_selection()
        self.detail.set(f'已回放选区：{model.source.name}；由四角重新计算矩阵，不直接使用保存的矩阵。')
        self.status.set('选区已恢复，可继续旋转、重画或另存；不会覆盖这次的原记录。')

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
    parser.add_argument('--report',type=Path,help='打开本入口已生成的 result.json 或 selection.json，不重新检测')
    args=parser.parse_args()
    try:
        if args.headless:
            if args.report: raise ValueError('--report 仅用于图形回看')
            path=run_batch(args.images or image_files(args.input_dir),args.output,
                           progress=lambda i,n,item:print(f'{i}/{n}: {Path(item["source"]).name}: {item["status"]}',flush=True))
            print(path)
            return int(any(x['status']=='error' for x in load_run(path)['items']))
        root=tk.Tk(); app=App(root,output_root=args.output,autostart=False)
        if args.report: app.load_document(args.report)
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
