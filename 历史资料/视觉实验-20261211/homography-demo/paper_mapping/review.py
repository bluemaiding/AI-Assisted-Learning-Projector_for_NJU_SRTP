"""小批量人工复核：草稿逐图隔离，已保存四角可恢复，不覆盖评测标注。"""
import hashlib
import json
from pathlib import Path

import numpy as np

from .session import Session


def signature(session):
    return json.dumps([session.corners, session.page_size, session.roi, session.confirm_a4])


class ReviewBatch:
    def __init__(self, sources, output_root):
        self.sources = [Path(p).resolve() for p in sources]
        if not self.sources or len(set(self.sources)) != len(self.sources):
            raise ValueError('批次图片须非空、不能重复')
        self.output_root = Path(output_root)
        self.sessions, self.saved, self.outputs = {}, {}, {}
        self.index = 0
        self.warnings = []
        # 新目录从不覆盖；每图按时间倒序找最近一次完整保存，损坏记录显式记警告。
        for path in sorted(self.output_root.glob('*/session.json'), reverse=True):
            try:
                payload = json.loads(path.read_text(encoding='utf-8'))
                source = Path(payload['source']['absolute_path']).resolve()
                if source not in self.sources or source in self.sessions:
                    continue
                if payload.get('corner_source') != 'manual':
                    continue
                session = Session.load(path)
                self.sessions[source] = session
                self.saved[source] = signature(session)
                self.outputs[source] = path.parent
            except (ValueError, OSError, KeyError, TypeError) as error:
                self.warnings.append(f'{path.name}: {error}')

    def get(self, index):
        source = self.sources[index]
        if source not in self.sessions:
            self.sessions[source] = Session(source)
        return self.sessions[source]

    def is_saved(self, index):
        source = self.sources[index]
        return source in self.sessions and self.saved.get(source) == signature(self.sessions[source])

    @property
    def saved_count(self):
        return sum(self.is_saved(i) for i in range(len(self.sources)))

    def record_saved(self, index, output):
        session = self.get(index)
        self.saved[session.source] = signature(session)
        self.outputs[session.source] = output


def load_manifest(path):
    """自动候选与人工 Session 分开存；只显示，不自动填入人工四角。"""
    path = Path(path).resolve()
    payload = json.loads(path.read_text(encoding='utf-8'))
    if payload.get('schema') != 'paper-review/1' or not payload.get('items'):
        raise ValueError('不支持或为空的复核批次')
    sources, automatic = [], {}
    for item in payload['items']:
        source = (path.parent / item['image']).resolve()
        if hashlib.sha256(source.read_bytes()).hexdigest() != item['sha256']:
            raise ValueError(f'批次源图已改变：{source.name}')
        quad = item.get('quad_image_px')
        if quad is not None:
            q = np.asarray(quad, dtype=float)
            if q.shape != (4, 2) or not np.isfinite(q).all():
                raise ValueError(f'自动候选四角格式错误：{source.name}')
        sources.append(source)
        automatic[source] = item
    if len(set(sources)) != len(sources):
        raise ValueError('批次图片不能重复')
    return sources, automatic
