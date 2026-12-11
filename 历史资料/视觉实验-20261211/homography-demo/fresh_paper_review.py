"""本机新照片检查入口；复用原来的四角标注工具，不修改既有照片或检测器。"""
from datetime import datetime
import json
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, ttk

from paper_mapping.fresh_review import prepare_batch, summarize_batch
from paper_mapping.gui import PaperMappingApp
from paper_mapping.review import load_manifest

HERE = Path(__file__).resolve().parent
BASELINE = HERE/'mapping-runs/five-photo-review-20261211-210925-315056/prepared/improvement-20261211-213830-875620/evaluation/results.json'


class FreshAnnotationApp(PaperMappingApp):
    """仅新批次采用“先保存再揭示”，不修改旧五张标注窗口。"""
    def __init__(self, root, **kwargs):
        super().__init__(root, **kwargs)
        root.title('新照片四角 · 先独立保存，再看自动框')
        def update_hint(parent):
            for widget in parent.winfo_children():
                if isinstance(widget, ttk.Label) and widget.cget('text') == '无需框题、无需像素级微调 · 选完四角后显示橙色自动框作对照':
                    widget.configure(text='无需框题、无需像素级微调 · 首次独立保存后，才显示橙色自动框')
                update_hint(widget)
        update_hint(root)
        self.status.set('先按实际纸边点四角并保存；保存前不显示自动框。无需框题目。')

    def paint_left(self):
        if not hasattr(self, 'show_auto'):
            return
        visible = self.show_auto.get()
        if self.batch and not self.batch.is_saved(self.batch.index):
            self.show_auto.set(False)
        try:
            super().paint_left()
        finally:
            self.show_auto.set(visible)

    def reveal_auto(self):
        if self.batch and not self.batch.is_saved(self.batch.index):
            self.show_auto.set(False)
            self.paint_left()
            self.status.set('请先独立选完四角并保存，再查看自动结果，避免照着算法的框标注。')
        else:
            super().reveal_auto()

    def save(self, output_root=None):
        output = super().save(output_root)
        self.show_auto.set(True)
        self.paint_left()
        self.status.set('首次保存的四角用于本轮统计。现在可以看橙色自动框；后续修改仅作复查。')
        return output


class FreshPhotoCheck:
    def __init__(self, root):
        self.root = root
        self.files = []
        self.manifest = None
        self.worker = None
        self.events = queue.Queue()
        self.annotator = None
        self._closed = False
        self.confirmed = tk.BooleanVar(root, value=False)
        self.status = tk.StringVar(root, value='目前还没有新的实拍测试结果。先新拍照片，再选择文件。')
        self.selection = tk.StringVar(root, value='未选择新照片')
        self.result = tk.StringVar(root, value='无新批次结果；测试程序通过，不等于算法识别准确。')
        root.title('新照片检查 · 不调参，先验证')
        root.geometry('900x650')
        root.minsize(820, 610)
        style = ttk.Style(root); style.theme_use('clam')
        style.configure('TLabel', font=('Microsoft YaHei UI', 11))
        style.configure('TButton', font=('Microsoft YaHei UI', 11), padding=8)
        main = ttk.Frame(root, padding=22); main.pack(fill='both', expand=True)
        ttk.Label(main, text='下一关：换一批新照片，看看算法还能不能找对纸',
                  font=('Microsoft YaHei UI', 17, 'bold')).pack(anchor='w', pady=(0, 15))
        instructions = (
            '先拍 5 张，作为小批先导检查，不把 5 张当作足够的准确率证明：\n'
            '① 普通光照、纸放正　② 纸稍微转动　③ 纸稍微移位\n'
            '④ 有一处自然阴影　⑤ 背景带电脑/杂物，但纸张仍完整可见\n\n'
            '每张都重新摆放再拍；纸张平放、四角完整入镜、周围留一些桌面。\n'
            '不要裁图、不要画框；不需要新硬件，用手机原照片即可。\n'
            '弯曲书页、纸边出画、手遮挡暂时另测，不混入这批完整单页。')
        ttk.Label(main, text=instructions, justify='left', wraplength=840).pack(anchor='w')
        ttk.Checkbutton(main, text='我确认是本轮重新拍摄的原照片，不是旧图改名、裁切或重新编码',
                        variable=self.confirmed).pack(anchor='w', pady=(15, 10))
        controls = ttk.Frame(main); controls.pack(fill='x', pady=6)
        self.choose_button = ttk.Button(controls, text='① 选择新照片', command=self.choose)
        self.choose_button.pack(side='left')
        self.start_button = ttk.Button(controls, text='② 检测并独立标注', command=self.start)
        self.start_button.pack(side='left', padx=8)
        self.resume_button = ttk.Button(controls, text='继续已建批次', command=self.resume)
        self.resume_button.pack(side='left', padx=8)
        ttk.Label(main, textvariable=self.selection, wraplength=840).pack(anchor='w', pady=7)
        ttk.Separator(main).pack(fill='x', pady=10)
        ttk.Label(main, text='标注时只看纸边点四角 → 保存 → 再显示自动框。首次保存用于统计。',
                  wraplength=840).pack(anchor='w')
        ttk.Button(main, text='③ 统计已保存的标注', command=self.summarize).pack(anchor='w', pady=10)
        ttk.Label(main, textvariable=self.result, wraplength=840, justify='left').pack(anchor='w', pady=5)
        ttk.Label(main, textvariable=self.status, wraplength=840, justify='left').pack(anchor='w', pady=10)
        self._timer = root.after(120, self.poll)
        root.bind('<Destroy>', self._on_destroy, add='+')
        root.protocol('WM_DELETE_WINDOW', self.close)

    def _on_destroy(self, event):
        if event.widget is self.root:
            self._closed = True
            # Tk 根窗口销毁后还可能有其它窗口运行；必须取消注册的轮询回调。
            if self._timer is not None:
                try:
                    self.root.after_cancel(self._timer)
                except tk.TclError:
                    pass
                self._timer = None

    def busy(self):
        return self.worker is not None and self.worker.is_alive()

    def choose(self):
        if self.busy():
            return
        files = filedialog.askopenfilenames(parent=self.root, title='选择本轮新拍摄的原照片',
            filetypes=[('照片', '*.jpg *.jpeg *.png *.bmp *.webp'), ('所有文件', '*.*')])
        if files:
            self.files = [Path(p) for p in files]
            self.selection.set(f'已选择 {len(files)} 张：' + '、'.join(p.name for p in self.files))

    def _job(self, action, kind):
        if self.busy():
            return
        def work():
            try:
                self.events.put((kind, action()))
            except Exception as error:
                self.events.put(('error', str(error)))
        self.worker = threading.Thread(target=work, daemon=False)
        self.worker.start()

    def start(self):
        if self.busy():
            return
        if not self.files or not self.confirmed.get():
            self.status.set('请先选择新照片，并确认是本轮重新拍摄，而不是旧图的副本。')
            return
        if self.annotator is not None and self.annotator.root.winfo_exists():
            self.status.set('请先完成或关闭当前标注窗口，避免同时建立两批。')
            self.annotator.root.lift()
            return
        output = HERE/'mapping-runs'/datetime.now().strftime('fresh-photo-%Y%m%d-%H%M%S-%f')
        # 历史新批次也进入排重范围；不能把第二次运行说成第二批独立新照片。
        reports = [BASELINE, *sorted((HERE/'mapping-runs').glob('fresh-photo-*/batch.json'))]
        sources = list(self.files)
        self.status.set('正在核对历史与准备新批次……')
        self._job(lambda: prepare_batch(sources, output, reports, capture_attested=True,
                  progress=lambda text: self.events.put(('status', text))), 'prepared')

    def open_annotations(self, manifest):
        payload = json.loads(Path(manifest).read_text(encoding='utf-8'))
        if payload.get('scope') != 'new_full_flat_single_page_pilot' or not payload.get('prepared_complete'):
            raise ValueError('请选择完整准备的新照片批次 batch.json，不要选择旧五张标注')
        sources, automatic = load_manifest(manifest)
        window = tk.Toplevel(self.root)
        self.annotator = FreshAnnotationApp(window, sources=sources, automatic=automatic,
                                            output_root=Path(manifest).parent/'annotations')
        self.manifest = Path(manifest)
        self.result.set('批次已准备；请在标注窗口点四角、保存。关闭标注窗口后，回来点“统计”。')
        self.status.set(f'本批结果目录：{self.manifest.parent}')

    def resume(self):
        if self.busy():
            return
        if self.annotator is not None and self.annotator.root.winfo_exists():
            self.annotator.root.lift(); return
        path = filedialog.askopenfilename(parent=self.root, title='选择新照片批次的 batch.json',
                                         initialdir=HERE/'mapping-runs', filetypes=[('批次 JSON', '*.json')])
        if path:
            try:
                self.open_annotations(path)
            except (ValueError, OSError, KeyError, TypeError) as error:
                self.status.set(str(error))

    def summarize(self):
        if self.busy():
            return
        if self.manifest is None:
            self.status.set('请先建立批次，或者通过“继续已建批次”打开保存记录。')
            return
        manifest = self.manifest
        def calculate():
            result = summarize_batch(manifest)
            directory = manifest.parent/datetime.now().strftime('assessment-%Y%m%d-%H%M%S-%f')
            directory.mkdir(exist_ok=False)
            file = directory/'summary.json'
            file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
            return result, file
        self._job(calculate, 'summary')

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'prepared':
                    self.open_annotations(value)
                elif kind == 'summary':
                    result, file = value; counts = result['counts']
                    self.result.set(f'首次保存 {result["saved"]}/{result["total"]} 张。'
                        f'粗区域吻合 {counts.get("rough_region_match",0)}；明显区域偏差 {counts.get("region_mismatch",0)}；'
                        f'未检出 {counts.get("not_detected",0)}；需人工确认 {counts.get("needs_confirmation",0)}；'
                        f'运行异常 {counts.get("detector_error",0)}；未标注 {counts.get("pending_annotation",0)}。\n'
                        '这不是精准边缘验收，也不是一般准确率证明。')
                    self.status.set(f'统计已保存：{file}')
                elif kind == 'error':
                    self.status.set('未完成：' + value)
                else:
                    self.status.set(value)
        except queue.Empty:
            pass
        except (ValueError, OSError, KeyError, TypeError) as error:
            self.status.set('未完成：' + str(error))
        if not self._closed:
            self._timer = self.root.after(120, self.poll)

    def close(self):
        if self.busy():
            self.status.set('正在准备/统计；请等本批结束再关闭，避免留下不完整记录。')
            return
        if self.annotator is not None and self.annotator.root.winfo_exists():
            self.annotator.close_review()
            if self.annotator.root.winfo_exists():
                return
        self.root.destroy()


def main():
    root = tk.Tk()
    FreshPhotoCheck(root)
    root.mainloop()


if __name__ == '__main__':
    main()

