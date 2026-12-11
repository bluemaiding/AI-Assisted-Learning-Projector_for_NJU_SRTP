"""只读的离线算法对照窗口，不检测新图片、不修改人工标注。

python -X utf8 paper_detection_viewer.py --results <evaluation/results.json>
左图叠框，右图只使用所选算法的有效四角；人工框永不作为自动展开输入。
"""
import argparse
import hashlib
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk

import cv2
import numpy as np

from paper_mapping.geometry import Mapping
from paper_mapping.gui import ImagePanel


def _validate_quad(quad):
    if quad is None:
        return
    q = np.asarray(quad, dtype=float)
    if q.shape != (4, 2) or not np.isfinite(q).all():
        raise ValueError('四角记录必须为 4×2 有限坐标')


def _source_bytes(item):
    """同一份字节先核对再解码，避免报告与后来替换的照片串用。"""
    data = Path(item['image']).read_bytes()
    if hashlib.sha256(data).hexdigest() != item['source_sha256']:
        raise ValueError(f'原图已变化，请重新评价：{item["image"]}')
    return data


def load_report(path):
    path = Path(path)
    report = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(report, dict) or report.get('schema') != 'paper-detector-evaluation/1':
        raise ValueError('不是本工具的纸张定位评价报告')
    items = report.get('items')
    if not isinstance(items, list) or not items:
        raise ValueError('报告没有图片记录')
    for item in items:
        if not isinstance(item, dict) or not all(k in item for k in ('image', 'source_sha256', 'new', 'old')):
            raise ValueError('图片记录不完整')
        for key in ('new', 'old'):
            result = item[key]
            if not isinstance(result, dict) or 'status' not in result or 'quad_image_px' not in result:
                raise ValueError('算法结果记录不完整')
            _validate_quad(result['quad_image_px'])
        _validate_quad(item.get('manual_quad'))
        _source_bytes(item)
    review_path = path.with_name('visual-review.json')
    if review_path.exists():
        review = json.loads(review_path.read_text(encoding='utf-8'))
        if review.get('schema') != 'paper-visual-review/1' or review.get('report_sha256') != hashlib.sha256(path.read_bytes()).hexdigest():
            raise ValueError('目视巡检记录不属于当前结果，请重新检查')
        # 附加只读注释，不覆盖检测结果；巡检不是检测器输入。
        report['_visual_review'] = {item['image']: item for item in review['items']}
    return report


class ResultPanel(ImagePanel):
    """复用已有缩放层，但不用人工标注窗口的空白提示。"""
    def __init__(self, parent, paint):
        self.empty_text = '这里没有自动展开图'
        super().__init__(parent, paint)
        self.configure(cursor='arrow')

    def redraw(self):
        if self.pil is not None:
            return super().redraw()
        self.delete('all')
        self.transform = self.photo = None
        self.create_text(max(1, self.winfo_width()) / 2, max(1, self.winfo_height()) / 2,
                         text=self.empty_text, fill='#64748b', font=('Microsoft YaHei UI', 12),
                         justify='center', width=max(200, self.winfo_width() - 40))


class DetectionViewer:
    def __init__(self, root, report):
        self.root, self.report = root, report
        self.items = report['items']
        if not self.items:
            raise ValueError('没有可预览的记录')
        self.index = 0
        self.mode = tk.StringVar(root, value='new')
        self.show_manual = tk.BooleanVar(root, value=True)
        self.show_comparison = tk.BooleanVar(root, value=True)
        self.picture = tk.StringVar(root)
        self.status = tk.StringVar(root)
        self.details = tk.StringVar(root)
        self.right_title = tk.StringVar(root, value='② 所选算法的候选区域展开（不是人工标注）')
        self.rotation = 0
        self.active_quad = None
        self.right_is_automatic = False
        self._image_index = None
        self._image = None
        self._warp_cache = {}
        root.title('纸张定位结果 · 新旧对照（只读）')
        root.minsize(1000, 700)
        width = min(1380, root.winfo_screenwidth() - 70)
        height = min(920, root.winfo_screenheight() - 90)
        root.geometry(f'{width}x{height}')
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('TLabel', font=('Microsoft YaHei UI', 10))
        style.configure('TButton', font=('Microsoft YaHei UI', 10), padding=(8, 5))
        style.configure('Title.TLabel', font=('Microsoft YaHei UI', 17, 'bold'))
        main = ttk.Frame(root, padding=16)
        main.pack(fill='both', expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(4, weight=1)
        ttk.Label(main, text='纸张定位：先看框有没有贴纸边，再看右侧展开',
                  style='Title.TLabel').grid(row=0, column=0, sticky='w')
        ttk.Label(main, text='橙＝新算法  紫＝旧算法  绿＝你的粗标注（仅作对照） · 本窗口只读，不需要再框一次').grid(
            row=1, column=0, sticky='w', pady=(6, 10))
        toolbar = ttk.Frame(main)
        toolbar.grid(row=2, column=0, sticky='ew', pady=(0, 8))
        ttk.Button(toolbar, text='上一张', command=lambda: self.navigate(-1)).pack(side='left')
        ttk.Button(toolbar, text='下一张', command=lambda: self.navigate(1)).pack(side='left', padx=6)
        self.labels = [f'{i+1:02d} · {Path(item["image"]).name}' for i, item in enumerate(self.items)]
        chooser = ttk.Combobox(toolbar, textvariable=self.picture, values=self.labels, state='readonly', width=36)
        chooser.pack(side='left', padx=(0, 12))
        chooser.bind('<<ComboboxSelected>>', lambda e: self._select(chooser.current()))
        for key, text in [('new', '看新算法'), ('old', '看旧算法')]:
            ttk.Radiobutton(toolbar, text=text, variable=self.mode, value=key,
                            command=self.render).pack(side='left', padx=4)
        ttk.Button(toolbar, text='右图旋转 90°', command=self.rotate_preview).pack(side='left', padx=10)
        heads = ttk.Frame(main)
        heads.grid(row=3, column=0, sticky='ew')
        heads.columnconfigure((0, 1), weight=1, uniform='head')
        ttk.Label(heads, text='① 原照片：所选算法粗线，另一算法细线；看整页而非局部题目').grid(
            row=0, column=0, sticky='w', pady=5)
        ttk.Label(heads, textvariable=self.right_title).grid(row=0, column=1, sticky='w', pady=5)
        panes = ttk.Frame(main)
        panes.grid(row=4, column=0, sticky='nsew')
        panes.columnconfigure((0, 1), weight=1, uniform='images')
        panes.rowconfigure(0, weight=1)
        self.left = ResultPanel(panes, self.paint_left)
        self.right = ResultPanel(panes, lambda: None)
        self.left.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
        self.right.grid(row=0, column=1, sticky='nsew', padx=(6, 0))
        options = ttk.Frame(main)
        options.grid(row=5, column=0, sticky='ew', pady=8)
        ttk.Checkbutton(options, text='显示人工粗框（绿，仅有 5 张）', variable=self.show_manual,
                        command=self.left.redraw).pack(side='left', padx=(0, 12))
        ttk.Checkbutton(options, text='同时显示另一算法', variable=self.show_comparison,
                        command=self.left.redraw).pack(side='left')
        ttk.Label(main, textvariable=self.details, wraplength=1280).grid(row=6, column=0, sticky='w', pady=3)
        ttk.Label(main, textvariable=self.status, wraplength=1280).grid(row=7, column=0, sticky='w', pady=3)
        ttk.Label(main, text='注意：展开尺寸仅为显示，不是毫米标定；不识别阅读方向。书页弯曲、纸边出画和漏检仍有限制。').grid(
            row=8, column=0, sticky='w', pady=(5, 0))
        self.render()

    def _select(self, index):
        self.index = max(0, min(len(self.items) - 1, index))
        self.rotation = 0
        self.render()

    def navigate(self, delta):
        self._select(self.index + delta)

    def rotate_preview(self):
        self.rotation = (self.rotation + 1) % 4
        self.render()

    def paint_left(self):
        item = self.items[self.index]
        if self.show_manual.get() and item.get('manual_quad') is not None:
            self.left.polygon(item['manual_quad'], outline='#00bd68', width=2, dash=(5, 4))
        # 只画记录中的真实结果；未检出不补框，更不能从人工标注回填。
        for key, color in [('old', '#b68ae2'), ('new', '#ff6424')]:
            quad = item[key].get('quad_image_px')
            if quad is not None and (self.show_comparison.get() or self.mode.get() == key):
                self.left.polygon(quad, outline=color, width=4 if self.mode.get() == key else 2)

    def render(self):
        item = self.items[self.index]
        self.picture.set(self.labels[self.index])
        key = self.mode.get()
        result = item[key]
        algorithm = '新算法' if key == 'new' else '旧算法'
        self.active_quad = None
        self.right_is_automatic = False
        self.right.empty_text = '没有自动展开图'
        self.right.set_image(None)  # 先清旧图，防止漏检/出画后还显示上一张的成功图。
        self.right_title.set(f'② {algorithm}：候选区域展开（不是人工标注）')
        scope = '开发图：粗人工框仅用于区域对照' if item.get('development_labeled') else '巡检图：无本轮人工标注，需目视复核'
        elapsed = result.get('elapsed_ms')
        timing = f' · 离线检测 {elapsed/1000:.2f} 秒' if isinstance(elapsed, (int, float)) else ''
        self.details.set(f'{self.index+1}/{len(self.items)} · {Path(item["image"]).name} · {scope}{timing}')
        review = self.report.get('_visual_review', {}).get(item['image'])
        if review:
            self.details.set(self.details.get() + ' · 助手目视：' + review['note'])
        try:
            for result_key in ('new', 'old'):
                _validate_quad(item[result_key].get('quad_image_px'))
            _validate_quad(item.get('manual_quad'))
            if self._image_index != self.index:
                data = _source_bytes(item)
                image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                if image is None:
                    raise ValueError('无法解码原图')
                self._image, self._image_index = image, self.index
                self._warp_cache.clear()
            self.left.set_image(self._image)
            # 同一原图切换算法时也要重绘叠框，不能依赖 set_image 的对象身份。
            self.left.redraw()
            quad = result.get('quad_image_px')
            if quad is not None:
                self.active_quad = np.asarray(quad, dtype=float).copy()
            if result['status'] == 'partial_page_needs_review':
                self.right.empty_text = '纸边接近画框或部分出画\n需要人工确认，不展示为完整纸面展开\n请看左侧橙框和原照片'
                self.status.set(f'{algorithm}：需要人工确认；不能把画框当作真实纸边，也不能证明整页完整。')
                self.right.redraw()
                return
            allowed = {'candidate_not_semantic_orientation', 'candidate'}
            if quad is None or result['status'] not in allowed:
                self.right.empty_text = '所选算法未检出可展开的纸张\n不使用人工四角补出一张假“自动结果”'
                self.status.set(f'{algorithm}：未检出；原因 {result["status"]}。可切换新旧算法查看对照。')
                self.right.redraw()
                return
            if key not in self._warp_cache:
                # 只按可见边长估计预览纵横比，不假定全部是 A4，不作物理尺寸推断。
                q = self.active_quad
                lengths = np.linalg.norm(np.roll(q, -1, axis=0) - q, axis=1)
                ratio = float(np.clip((lengths[0]+lengths[2]) / max(1, lengths[1]+lengths[3]), .3, 3.0))
                size = (1188, max(2, round(1188/ratio))) if ratio >= 1 else (max(2, round(1188*ratio)), 1188)
                mapping = Mapping(q, (self._image.shape[1], self._image.shape[0]), size)
                self._warp_cache[key] = mapping.warp(self._image)
            self.right.set_image(np.ascontiguousarray(np.rot90(self._warp_cache[key], -self.rotation)))
            self.right_is_automatic = True
            self.status.set(f'{algorithm}候选展开；请自行核对是否整页贴边（不是已验证正确）。'
                            f'阅读方向未识别，可用“右图旋转 90°”调整。当前旋转 {self.rotation*90}°。')
            if key == 'new' and review and review['category'] == 'obvious_wrong_region':
                self.status.set('助手目视误框：' + review['note'] + '。右侧保留算法原始错误输出用于复查，不算成功。')
        except (ValueError, OSError, KeyError, TypeError, cv2.error) as error:
            self._image_index = None
            self.left.empty_text = '图片或结果不可用'
            self.left.set_image(None)
            self.right.empty_text = '无法生成自动展开图'
            self.right.set_image(None)
            self.active_quad = None
            self.status.set(f'无法预览：{error}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', type=Path, required=True)
    args = parser.parse_args()
    try:
        report = load_report(args.results)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(2, f'无法打开结果：{error}\n')
    root = tk.Tk()
    DetectionViewer(root, report)
    root.mainloop()


if __name__ == '__main__':
    main()
