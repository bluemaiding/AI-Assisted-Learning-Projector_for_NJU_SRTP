"""Tkinter 交互层：显示坐标只用于交互，几何数据始终存原图/展开图坐标。"""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import cv2
import numpy as np
from PIL import Image, ImageTk

from .geometry import ViewTransform
from .session import Session
from .review import ReviewBatch

HERE = Path(__file__).resolve().parent.parent
REPO = HERE.parent
OUTPUT = HERE/'mapping-runs'
CORNER_NAMES = ['1 左上', '2 右上', '3 右下', '4 左下']


class ImagePanel(tk.Canvas):
    def __init__(self, parent, paint):
        super().__init__(parent, bg='#e8edf2', highlightthickness=0, cursor='crosshair',
                         width=420, height=460)
        self.paint = paint
        self.array = self.pil = self.photo = self.transform = None
        self.bind('<Configure>', lambda event: self.redraw())

    def set_image(self, array):
        if array is not self.array:
            self.array = array
            self.pil = Image.fromarray(cv2.cvtColor(array, cv2.COLOR_BGR2RGB)) if array is not None else None
        self.redraw()

    def redraw(self):
        self.delete('all')
        if self.pil is None:
            self.transform = None
            self.create_text(max(1, self.winfo_width())/2, max(1, self.winfo_height())/2,
                             text='左侧选完四角后，这里显示展开纸面\n四角选好即可保存；框题目是可选操作',
                             fill='#64748b', font=('Microsoft YaHei UI', 12), justify='center')
            return
        self.transform = ViewTransform(self.pil.size, (self.winfo_width(), self.winfo_height()))
        self.photo = ImageTk.PhotoImage(self.pil.resize(self.transform.draw_size, Image.Resampling.LANCZOS))
        self.create_image(*self.transform.offset, image=self.photo, anchor='nw')
        self.paint()

    def polygon(self, points, **kwargs):
        if self.transform is not None:
            flat = np.array([self.transform.to_view(p) for p in points]).ravel().tolist()
            self.create_polygon(*flat, fill='', tags='annotation', **kwargs)


class PaperMappingApp:
    def __init__(self, root, source=None, *, sources=None, output_root=OUTPUT, automatic=None):
        self.root = root
        self.output_root = Path(output_root)
        self.batch = ReviewBatch(sources, self.output_root) if sources is not None else None
        self.automatic = automatic or {}
        self.session = None
        self.selected_corner = self.drag_corner = None
        self.drag_origin = None
        self.roi_start = self.roi_preview = None
        self.last_output = None
        root.title('纸面坐标实验室 · 照片离线验证')
        root.minsize(1000, 720)
        if root.winfo_width() <= 1:
            width, height = min(1320, root.winfo_screenwidth()-80), min(900, root.winfo_screenheight()-100)
            root.geometry(f'{width}x{height}')
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('TFrame', background='#f7f9fc')
        style.configure('TLabel', background='#f7f9fc', foreground='#1e293b', font=('Microsoft YaHei UI', 10))
        style.configure('TButton', font=('Microsoft YaHei UI', 10), padding=(10, 6))
        style.configure('Title.TLabel', font=('Microsoft YaHei UI', 17, 'bold'))
        style.configure('Hint.TLabel', foreground='#64748b')
        main = ttk.Frame(root, padding=16)
        main.pack(fill='both', expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(5, weight=1)
        ttk.Label(main, text='逐张找纸检查：点四角 → 保存并下一张' if self.batch else '照片 → 展开纸面 → 选区回贴',
                  style='Title.TLabel').grid(row=0, column=0, sticky='w')
        ttk.Label(main, text='无需框题、无需像素级微调 · 选完四角后显示橙色自动框作对照' if self.batch else
                  '只验证照片坐标链路 · 不连接硬件 · 不评价真实投影精度',
                  style='Hint.TLabel').grid(row=1, column=0, sticky='w', pady=(2, 12))

        files = self.batch.sources if self.batch else sorted(
            p for p in (REPO/'pic').glob('*') if p.suffix.lower() in {'.png', '.jpg', '.jpeg', '.bmp', '.webp'})
        self.pic_files = {p.name: p for p in files}
        toolbar = ttk.Frame(main)
        toolbar.grid(row=2, column=0, sticky='ew', pady=(0, 8))
        ttk.Label(toolbar, text='本批素材' if self.batch else 'pic 素材').pack(side='left', padx=(0, 8))
        self.picture = tk.StringVar()
        chooser = ttk.Combobox(toolbar, textvariable=self.picture, values=list(self.pic_files), width=27, state='readonly')
        chooser.pack(side='left', padx=(0, 8))
        chooser.bind('<<ComboboxSelected>>', lambda e: self._guard(lambda: self.load_source(self.pic_files[self.picture.get()])))
        if self.batch:
            ttk.Button(toolbar, text='上一张', command=lambda: self._guard(lambda: self.navigate(-1))).pack(side='left', padx=4)
            ttk.Button(toolbar, text='下一张', command=lambda: self._guard(lambda: self.navigate(1))).pack(side='left', padx=4)
        else:
            ttk.Button(toolbar, text='打开其他图片', command=self.open_image).pack(side='left', padx=4)
            ttk.Button(toolbar, text='载入会话 JSON', command=self.open_session).pack(side='left', padx=4)
        ttk.Button(toolbar, text='撤销一角', command=self.undo).pack(side='left', padx=4)
        ttk.Button(toolbar, text='重选四角', command=self.clear).pack(side='left', padx=4)

        options = ttk.Frame(main)
        options.grid(row=3, column=0, sticky='ew', pady=(0, 8))
        ttk.Label(options, text='展开画布（px）').pack(side='left')
        self.page_width, self.page_height = tk.StringVar(value='840'), tk.StringVar(value='1188')
        ttk.Entry(options, textvariable=self.page_width, width=6).pack(side='left', padx=5)
        ttk.Label(options, text='×').pack(side='left')
        ttk.Entry(options, textvariable=self.page_height, width=6).pack(side='left', padx=5)
        ttk.Button(options, text='应用尺寸（清选区）', command=self.apply_size).pack(side='left', padx=4)
        self.a4 = tk.BooleanVar(value=False)
        ttk.Checkbutton(options, text='我确认这是一张完整 A4（仅用于坐标换算）',
                        variable=self.a4, command=self._sync_a4).pack(side='left', padx=8)
        if self.batch:
            options.grid_remove()  # 批量粗标注不让画布尺寸、毫米换算分散注意力。

        heads = ttk.Frame(main)
        heads.grid(row=4, column=0, sticky='ew')
        heads.columnconfigure((0, 1), weight=1, uniform='heading')
        ttk.Label(heads, text='① 原图：依纸面阅读方向，点左上 → 右上 → 右下 → 左下').grid(row=0, column=0, sticky='w', pady=5)
        ttk.Label(heads, text='② 展开预览：检查方向即可；不用框题' if self.batch else
                  '② 展开图：拖动框选；左图同步显示回贴四边形').grid(row=0, column=1, sticky='w', pady=5)
        panes = ttk.Frame(main)
        panes.grid(row=5, column=0, sticky='nsew')
        panes.columnconfigure((0, 1), weight=1, uniform='images')
        panes.rowconfigure(0, weight=1)
        self.left = ImagePanel(panes, self.paint_left)
        self.right = ImagePanel(panes, self.paint_right)
        self.left.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
        self.right.grid(row=0, column=1, sticky='nsew', padx=(6, 0))
        self.left.bind('<ButtonPress-1>', self.left_press)
        self.left.bind('<B1-Motion>', self.left_motion)
        self.left.bind('<ButtonRelease-1>', self.left_release)
        self.right.bind('<ButtonPress-1>', self.roi_press)
        self.right.bind('<B1-Motion>', self.roi_motion)
        self.right.bind('<ButtonRelease-1>', self.roi_release)
        self.right.bind('<Escape>', lambda e: self.cancel_roi())

        self.details = tk.StringVar(value='请选择图片')
        self.status = tk.StringVar(value='准备就绪')
        ttk.Label(main, textvariable=self.details, style='Hint.TLabel', wraplength=1200).grid(row=6, column=0, sticky='w', pady=(8, 3))
        actions = ttk.Frame(main)
        actions.grid(row=7, column=0, sticky='ew', pady=4)
        self.save_button = ttk.Button(actions, text='③ 保存图片与会话', command=lambda: self._guard(self.save))
        self.save_button.pack(side='left')
        self.save_next_button = None
        self.show_auto = tk.BooleanVar(value=False)
        if self.batch:
            self.save_next_button = ttk.Button(actions, text='保存并下一张', command=lambda: self._guard(self.save_next))
            self.save_next_button.pack(side='left', padx=6)
            ttk.Checkbutton(actions, text='查看自动框（橙）', variable=self.show_auto,
                            command=self.reveal_auto).pack(side='left', padx=6)
        ttk.Button(actions, text='清除选区', command=self.clear_roi).pack(side='left', padx=8)
        self.output_button = ttk.Button(actions, text='查看最近保存结果', command=self.show_output, state='disabled')
        self.output_button.pack(side='left')
        if not self.batch:
            ttk.Label(actions, text='选中角点后：方向键 1 原图 px，Shift+方向键 10 px',
                      style='Hint.TLabel').pack(side='right')
        ttk.Label(main, textvariable=self.status, wraplength=1200).grid(row=8, column=0, sticky='w', pady=(5, 0))
        for key, dx, dy in [('Left', -1, 0), ('Right', 1, 0), ('Up', 0, -1), ('Down', 0, 1)]:
            self.left.bind(f'<{key}>', lambda e, x=dx, y=dy: self.nudge(x, y))
            self.left.bind(f'<Shift-{key}>', lambda e, x=dx, y=dy: self.nudge(10*x, 10*y))
        if self.batch:
            source = files[0]
            self.root.title('纸张四角标注 · 逐张复核')
            self.root.protocol('WM_DELETE_WINDOW', self.close_review)
        elif source is None:
            source = self.pic_files.get('20261129-205659.png', files[0] if files else None)
        if source is not None:
            self.load_source(source)

    def _guard(self, action):
        try:
            return action()
        except (ValueError, OSError, KeyError, TypeError) as error:
            self.status.set(str(error))
            messagebox.showerror('操作未完成', str(error), parent=self.root)
            return None

    def load_source(self, path):
        path = Path(path).resolve()
        if self.batch:
            self.batch.index = self.batch.sources.index(path)
            new = self.batch.get(self.batch.index)
        else:
            new = Session(path)
        self.session = new
        self.a4.set(new.confirm_a4)
        self.page_width.set(str(new.page_size[0]))
        self.page_height.set(str(new.page_size[1]))
        self.show_auto.set(bool(self.batch and new.mapping is not None))
        self.last_output = self.batch.outputs.get(path) if self.batch else None
        self.output_button.configure(state='normal' if self.last_output else 'disabled')
        self.picture.set(new.source.name if new.source.name in self.pic_files else '')
        self.selected_corner = self.drag_corner = None
        self.roi_start = self.roi_preview = None
        self.status.set(f'已打开 {new.source.name}。请从印刷页面左上角开始；四角必须完整可见。')
        if self.batch and self.batch.warnings:
            self.status.set(f'已打开 {new.source.name}；{len(self.batch.warnings)} 份旧保存记录无法恢复，请检查或重选。')
        self.render()

    @property
    def batch_index(self):
        return self.batch.index if self.batch else 0

    @property
    def saved_count(self):
        return self.batch.saved_count if self.batch else 0

    def navigate(self, delta):
        if self.batch:
            index = max(0, min(len(self.batch.sources)-1, self.batch.index+delta))
            self.load_source(self.batch.sources[index])  # 每张各有 Session，未保存草稿不串图。

    def save_next(self):
        output = self.save()
        if self.batch.index < len(self.batch.sources)-1:
            self.navigate(1)
        elif self.saved_count == len(self.batch.sources):
            self.status.set(f'本批 {self.saved_count} 张已全部保存，可以关闭窗口；也可返回检查。')
        else:
            self.status.set(f'本张已保存；本批共保存 {self.saved_count}/{len(self.batch.sources)} 张，请返回补齐。')
        return output

    def close_review(self):
        dirty = any((s.corners or p in self.batch.saved) and not self.batch.is_saved(i)
                    for i, p in enumerate(self.batch.sources) if (s := self.batch.sessions.get(p)) is not None)
        if dirty and not messagebox.askyesno('还有未保存的四角', '退出会丢失未保存的选点，仍要退出吗？', parent=self.root):
            return
        self.root.destroy()

    def reveal_auto(self):
        self.paint_left()
        if self.show_auto.get() and self.session is not None:
            item = self.automatic.get(self.session.source, {})
            if item.get('quad_image_px') is None:
                self.status.set('这张自动检测未检出；不补假框。请按实际纸边手选四角。')
            else:
                self.status.set('橙色为自动候选，绿色为你手选；自动结果不会写入人工四角。')

    def open_image(self):
        path = filedialog.askopenfilename(parent=self.root, initialdir=REPO/'pic',
            filetypes=[('图片', '*.png *.jpg *.jpeg *.bmp *.webp'), ('所有文件', '*.*')])
        if path:
            self._guard(lambda: self.load_source(path))

    def open_session(self):
        path = filedialog.askopenfilename(parent=self.root, initialdir=OUTPUT,
                                         filetypes=[('会话 JSON', '*.json')])
        if not path:
            return
        session = self._guard(lambda: Session.load(path))
        if session is not None:
            self.session = session
            self.a4.set(session.confirm_a4)
            self.page_width.set(str(session.page_size[0]))
            self.page_height.set(str(session.page_size[1]))
            self.picture.set(session.source.name if session.source.name in self.pic_files else '')
            self.selected_corner = self.drag_corner = None
            self.roi_start = self.roi_preview = None
            self.status.set(f'已校验源图并重建映射：{Path(path).parent.name}')
            self.render()

    def _sync_a4(self):
        if self.session is not None:
            self.session.confirm_a4 = self.a4.get()
            self.render_details()

    def apply_size(self):
        if self.session is None:
            return
        def apply():
            size = int(self.page_width.get()), int(self.page_height.get())
            if self.session.mapping is None:
                raise ValueError('请先按默认画布选完四角，再应用自定义尺寸')
            self.session.set_quad(self.session.corners, size)
            self.roi_start = self.roi_preview = None
            self.status.set('展开尺寸已更新，旧选区已清除；请重新框选。')
            self.render()
        self._guard(apply)

    def clear(self):
        if self.session is not None:
            self.session.clear()
            self.selected_corner = self.drag_corner = None
            self.roi_start = self.roi_preview = None
            self.status.set('四角已清除，请重新从印刷页面左上开始选择。')
            self.render()

    def undo(self):
        if self.session is not None:
            self.session.undo_corner()
            self.selected_corner = self.drag_corner = None
            self.roi_start = self.roi_preview = None
            self.status.set('已撤销一角，展开图与旧选区已清除。')
            self.render()

    def left_press(self, event):
        if self.session is None or self.left.transform is None:
            return
        self.left.focus_set()
        p = self.left.transform.to_image((event.x, event.y))
        if p is None:
            return  # 留白不是图片内容，不能选作角点。
        if self.session.mapping is not None:
            displayed = [self.left.transform.to_view(c) for c in self.session.corners]
            distances = np.linalg.norm(np.array(displayed)-[event.x, event.y], axis=1)
            index = int(np.argmin(distances))
            if distances[index] <= 14:
                self.selected_corner = self.drag_corner = index
                self.drag_origin = np.array([event.x, event.y], dtype=float)
                self.paint_left()
                self.status.set(f'选中 {CORNER_NAMES[index]}。可拖动，或用方向键微调。')
            else:
                self.status.set('四角已齐，可以保存；右侧框题为可选操作。重选请用上方按钮。')
            return
        try:
            self.session.add_corner(p)
            if self.batch and self.session.mapping is not None:
                self.show_auto.set(True)  # 点完才揭示候选，避免用算法结果充当人工答案。
            self.status.set('四角已齐，请检查右图方向和边界，然后保存；不必框选题目。' if self.session.mapping else
                            f'已选 {len(self.session.corners)} 角；下一角：{CORNER_NAMES[len(self.session.corners)]}')
        except ValueError as error:
            self.status.set(str(error))
        self.render()

    def left_motion(self, event):
        if self.drag_corner is not None:
            # 拖动预览只画标记；松开时才重新 warp 12MP 图，避免每个鼠标事件都重算。
            self.paint_left()
            self.left.create_oval(event.x-7, event.y-7, event.x+7, event.y+7,
                                  outline='#a855f7', width=2, tags='annotation')

    def left_release(self, event):
        if self.drag_corner is None:
            return
        index, self.drag_corner = self.drag_corner, None
        origin, self.drag_origin = self.drag_origin, None
        # 单击只选中，不把已有亚像素角吸附到屏幕整数像素、也不清空选区。
        if origin is None or np.linalg.norm(np.array([event.x, event.y])-origin) < 2:
            self.paint_left()
            return
        p = self.left.transform.to_image((event.x, event.y), clamp=True)
        if np.linalg.norm(p-np.array(self.session.corners[index])) < 1e-6:
            return
        try:
            self.session.move_corner(index, p)
            self.status.set('角点已更新；旧选区已清除，请在右侧重新框选。')
        except ValueError as error:
            self.status.set(str(error))
        self.render()

    def nudge(self, dx, dy):
        if self.session is None or self.selected_corner is None or self.session.mapping is None:
            return 'break'
        try:
            p = np.array(self.session.corners[self.selected_corner])+[dx, dy]
            self.session.move_corner(self.selected_corner, p)
            self.status.set('角点按原图像素微调；旧选区已清除。')
        except ValueError as error:
            self.status.set(str(error))
        self.render()
        return 'break'

    def roi_press(self, event):
        if self.session is None or self.session.mapping is None or self.right.transform is None:
            return
        self.right.focus_set()
        self.roi_start = self.right.transform.to_image((event.x, event.y))
        self.roi_preview = None

    def roi_motion(self, event):
        if self.roi_start is None:
            return
        end = self.right.transform.to_image((event.x, event.y), clamp=True)
        try:
            self.roi_preview = self.session.mapping.roi_points((*self.roi_start, *end))
        except ValueError:
            self.roi_preview = None
        self.paint_left()
        self.paint_right()

    def roi_release(self, event):
        if self.roi_start is None:
            return
        end = self.right.transform.to_image((event.x, event.y), clamp=True)
        try:
            self.session.set_roi((*self.roi_start, *end))
            self.status.set('选区已映射回原图。检查是否贴合相同题目，再点击“保存图片与会话”。')
        except ValueError as error:
            self.status.set(str(error))
        self.roi_start = self.roi_preview = None
        self.render()

    def cancel_roi(self):
        self.roi_start = self.roi_preview = None
        self.render()

    def clear_roi(self):
        if self.session is not None:
            self.session.roi = None
            self.roi_start = self.roi_preview = None
            self.render()

    def _roi_points(self):
        if self.roi_preview is not None:
            return self.roi_preview
        if self.session is not None and self.session.roi is not None:
            return self.session.mapping.roi_points(self.session.roi)
        return None

    def paint_left(self):
        self.left.delete('annotation')
        if self.session is None or self.left.transform is None:
            return
        if self.show_auto.get():
            quad = self.automatic.get(self.session.source, {}).get('quad_image_px')
            if quad is not None:
                self.left.polygon(quad, outline='#fb923c', width=3)
        corners = self.session.corners
        if len(corners) >= 2:
            if len(corners) == 4:
                self.left.polygon(corners, outline='#4ade80', width=2)
            else:
                flat = np.array([self.left.transform.to_view(p) for p in corners]).ravel().tolist()
                self.left.create_line(*flat, fill='#4ade80', width=2, tags='annotation')
        for i, p in enumerate(corners):
            x, y = self.left.transform.to_view(p)
            color = '#c084fc' if i == self.selected_corner else '#4ade80'
            self.left.create_oval(x-5, y-5, x+5, y+5, outline=color, width=2, tags='annotation')
            self.left.create_text(x+8, y+9, text=CORNER_NAMES[i], anchor='nw', fill=color,
                                   font=('Microsoft YaHei UI', 10, 'bold'), tags='annotation')
        roi = self._roi_points()
        if roi is not None and self.session.mapping is not None:
            self.left.polygon(self.session.mapping.to_image(roi), outline='#fb923c', width=3)

    def paint_right(self):
        self.right.delete('annotation')
        roi = self._roi_points()
        if roi is not None:
            self.right.polygon(roi, outline='#fb923c', width=3)

    def render_details(self):
        if self.session is None:
            return
        text = f'原图 {self.session.image_size[0]}×{self.session.image_size[1]} px  |  已选 {len(self.session.corners)}/4 角'
        if self.batch:
            text = f'第 {self.batch.index+1}/{len(self.batch.sources)} 张 · 已保存 {self.saved_count}/{len(self.batch.sources)} 张  |  ' + text
            item = self.automatic.get(self.session.source, {})
            text += '  |  自动：' + ('有候选' if item.get('quad_image_px') is not None else
                                    ('运行异常' if item.get('error') else '未检出'))
        if self.session.mapping is not None:
            text += f'  |  展开 {self.session.page_size[0]}×{self.session.page_size[1]} px'
        if self.selected_corner is not None and self.session.mapping is not None:
            p = self.session.corners[self.selected_corner]
            text += f'  |  {CORNER_NAMES[self.selected_corner]} 原图 ({p[0]:.1f}, {p[1]:.1f})'
        if self.session.roi is not None:
            points = self.session.mapping.roi_points(self.session.roi)
            norm = points/(np.array(self.session.page_size)-1)
            text += f'  |  选区归一化 ({norm[0,0]:.3f}, {norm[0,1]:.3f})→({norm[2,0]:.3f}, {norm[2,1]:.3f})'
        self.details.set(text)
        state = 'normal' if self.session.mapping is not None else 'disabled'
        self.save_button.configure(state=state)
        if self.save_next_button is not None:
            self.save_next_button.configure(state=state, text='保存并完成' if self.batch.index == len(self.batch.sources)-1 else '保存并下一张')

    def render(self):
        if self.session is not None:
            self.left.set_image(self.session.image)
            self.right.set_image(self.session.rectified)
            self.render_details()

    def save(self, output_root=None):
        if self.session is None:
            raise ValueError('尚未打开图片')
        self._sync_a4()
        self.last_output = self.session.export(output_root or self.output_root)
        if self.batch:
            self.batch.record_saved(self.batch.index, self.last_output)
            self.render_details()
        self.status.set(f'已保存到：{self.last_output}')
        self.output_button.configure(state='normal')
        return self.last_output

    def show_output(self):
        if self.last_output is not None:
            import os
            if os.name == 'nt':
                os.startfile(self.last_output)
            else:
                messagebox.showinfo('结果目录', str(self.last_output), parent=self.root)
