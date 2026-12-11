"""旧记录只读适配：旧绝对路径在内存中映射，原报告和首次人工标注保持原样。"""
import json
from pathlib import Path

from workspace import load_migration, resolve_legacy


def read_record(path, root, plan=None):
    root=Path(root).resolve()
    plan=plan or load_migration(root)
    path=resolve_legacy(path,root,plan)
    payload=json.loads(path.read_text(encoding='utf-8'))
    old_root=Path(plan['source_root'])
    # 精确映射文件路径，不盲目替换笔记里的普通文字或重写冻结证据。
    mapping={str(old_root/x['from']).casefold():x for x in plan['files']}
    checked={}
    def visit(value):
        if isinstance(value,dict): return {key:visit(item) for key,item in value.items()}
        if isinstance(value,list): return [visit(item) for item in value]
        if isinstance(value,str) and str(Path(value)).casefold() in mapping:
            if value not in checked: checked[value]=str(resolve_legacy(value,root,plan))
            return checked[value]
        return value
    return visit(payload)
