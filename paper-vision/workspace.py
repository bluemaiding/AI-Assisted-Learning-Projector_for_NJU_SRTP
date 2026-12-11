"""有清单、有校验、失败回滚的视觉资料迁移；不触碰清单以外的工程。"""
from datetime import datetime
import hashlib
import json
from pathlib import Path

LEGACY = ('homography-demo', 'paper-bench', 'paper-track', 'pic', 'paper_track_demo.py')
ARCHIVE = Path('历史资料/视觉实验-20261211')
IMAGES = {'.jpg', '.jpeg', '.png', '.bmp', '.webp'}


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def inside(root, relative):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if path == root or not path.is_relative_to(root):
        raise ValueError(f'路径超出工作区：{relative}')
    return path


def legacy_files(root):
    files = []
    for name in LEGACY:
        path = inside(root, name)
        if path.is_file():
            files.append(path)
        elif path.is_dir():
            files.extend(p for p in path.rglob('*') if p.is_file())
    return sorted(files)


def is_original(relative):
    parts = relative.parts
    return (relative.suffix.lower() in IMAGES and (
        len(parts) == 2 and parts[0] == 'pic' or
        len(parts) == 3 and parts[:2] == ('paper-bench', 'photos') or
        len(parts) == 3 and parts[:2] == ('homography-demo', 'photos') and
        relative.stem in {f'{prefix}photo{i}' for prefix in ('', 'new_') for i in range(1, 5)}))


def make_plan(root):
    root = Path(root).resolve()
    files, taken = [], set()
    for source in legacy_files(root):
        relative = source.relative_to(root)
        checksum = digest(source)
        original = is_original(relative)
        target = Path('历史图片') / source.name if original else ARCHIVE / relative
        if str(target).casefold() in taken:
            target = target.with_name(f'{target.stem}-{checksum[:10]}{target.suffix}')
        if str(target).casefold() in taken:
            raise ValueError(f'无法消除目标文件名冲突：{source}')
        taken.add(str(target).casefold())
        files.append({'from': relative.as_posix(), 'to': target.as_posix(),
                      'bytes': source.stat().st_size, 'sha256': checksum,
                      'kind': 'original' if original else 'historical'})
    return {'schema': 'paper-workspace-migration/1', 'source_root': str(root),
            'created_at': datetime.now().astimezone().isoformat(), 'files': files,
            'preserved': ['待测图片', 'esp32-bringup', 'serial-link', 'memory', '.git'],
            'detector_changed': False}


def apply_plan(root, plan):
    root = Path(root).resolve()
    entries = plan['files']
    # 所有路径、冲突和输入版本先检查完，再进行第一次移动。
    expected = {inside(root, x['from']) for x in entries}
    if set(legacy_files(root)) != expected:
        raise ValueError('待迁移文件集合发生变化，请重新盘点')
    destinations = set()
    for item in entries:
        source, target = inside(root, item['from']), inside(root, item['to'])
        if target in expected or target in destinations:
            raise ValueError('目标与原文件或其他目标冲突')
        destinations.add(target)
        if target.exists():
            raise FileExistsError(target)
        if not source.is_file() or digest(source) != item['sha256']:
            raise ValueError(f'源文件发生变化：{source}')
    moved = []
    try:
        for item in entries:
            source, target = inside(root, item['from']), inside(root, item['to'])
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)  # 同卷改名，不重编码图片，也不覆盖文件。
            moved.append((source, target))
        for item in entries:
            if digest(inside(root, item['to'])) != item['sha256']:
                raise ValueError(f'迁移后校验失败：{item["to"]}')
    except Exception:
        for source, target in reversed(moved):
            source.parent.mkdir(parents=True, exist_ok=True)
            target.rename(source)
        raise
    # 只去除已搬空的旧目录；rmdir 在非空时会拒绝，绝不递归删除数据。
    for name in LEGACY:
        folder = inside(root, name)
        if folder.is_dir():
            for sub in sorted((p for p in folder.rglob('*') if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
                sub.rmdir()
            folder.rmdir()
    return {'verified_files': len(entries), 'verified_bytes': sum(x['bytes'] for x in entries),
            'original_images': sum(x['kind'] == 'original' for x in entries), 'deleted_files': 0}


def resolve_legacy(path, root, plan):
    """按迁移表读取旧记录的源图路径；不改写旧报告的字节或哈希。"""
    root = Path(root).resolve()
    old_root = Path(plan['source_root'])
    path = Path(path)
    try:
        relative = path.relative_to(old_root).as_posix() if path.is_absolute() else path.as_posix()
    except ValueError:
        raise ValueError(f'旧路径不属于记录的项目：{path}') from None
    for item in plan['files']:
        if relative.casefold() == item['from'].casefold():
            target = inside(root, item['to'])
            if not target.is_file() or digest(target) != item['sha256']:
                raise ValueError(f'迁移文件缺失或已变化：{target}')
            return target
    target = inside(root, relative)
    if not target.is_file():
        raise ValueError(f'旧记录路径找不到：{path}')
    return target


def load_migration(root):
    return json.loads((Path(root) / '历史资料/迁移记录.json').read_text(encoding='utf-8'))
