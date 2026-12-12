"""实拍与实际 Tk 事件回归；脚本框选不冒充用户选题，不评估检测精度。

运行：python -X utf8 paper-vision/verify_selection.py
输出：检测结果/坐标闭环验证-时间/；不改原图、归档、检测器或已有检测记录。
"""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import tkinter as tk
import uuid

import numpy as np
from PIL import ImageGrab

from app import App
from pipeline import image_files, load_run, read_image, run_batch, write_json
from selection import PaperSelection

ROOT=Path(__file__).resolve().parent.parent


def hashes(paths):
    return {p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def capture_window(root, path):
    """按本工具 HWND 捕获，避免桌面截图误收其他应用或被遮挡的窗口。"""
    import ctypes
    from ctypes import wintypes
    user32=ctypes.WinDLL('user32',use_last_error=True)
    user32.GetAncestor.argtypes=[wintypes.HWND,wintypes.UINT]
    user32.GetAncestor.restype=wintypes.HWND
    handle=user32.GetAncestor(root.winfo_id(),2)  # GA_ROOT：Tk 顶层包装窗口。
    if not handle: raise OSError('无法定位测试窗口')
    root.update_idletasks()
    image=ImageGrab.grab(window=int(handle))
    image.save(path)
    return image


def snapshot_sources():
    paths=[]
    for folder in ('待测图片','历史图片','memory','历史资料'):
        paths.extend(p for p in (ROOT/folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts)
    paths.append(ROOT/'paper-vision/detector.py')
    return hashes(paths)


def wait_for(root, predicate, timeout=30):
    deadline=time.monotonic()+timeout
    while not predicate() and time.monotonic()<deadline:
        root.update(); time.sleep(.01)
    root.update()
    if not predicate(): raise AssertionError('等待界面任务超时')


def verify(output):
    before=snapshot_sources()
    summary={'schema':'paper-selection-verification/1',
             'created_at':datetime.now().astimezone().isoformat(),
             'selection_input':'scripted_mouse_events_not_user',
             'physical_projection_tested':False,'cloud_ocr_called':False,
             'detector_accuracy_measured':False,'cases':[]}
    output.mkdir(parents=True,exist_ok=False)
    tests=subprocess.run([sys.executable,'-X','utf8','-m','unittest','discover',
        '-s','paper-vision','-p','test_*.py','-v'],cwd=ROOT,capture_output=True,encoding='utf-8')
    (output/'tests.log').write_text(tests.stdout+tests.stderr,encoding='utf-8')
    summary['tests_exit_code']=tests.returncode
    if tests.returncode: raise AssertionError('自动测试失败，详见 tests.log')

    sources=image_files(ROOT/'待测图片')
    report=run_batch(sources,output/'实拍检测')
    payload=load_run(report)
    summary['report']=str(report.relative_to(ROOT))
    summary['detector_counts']=payload['counts']
    # 从实拍图重新计算，而不是将旧坐标直接塞入流程。
    old=ROOT/'检测结果/20261211-234301-632276-08a938/result.json'
    if old.is_file():
        previous={x['source_sha256']:x for x in load_run(old)['items']}
        compared=[]
        for item in payload['items']:
            previous_item=previous.get(item['source_sha256'])
            if previous_item is not None:
                assert item['status']==previous_item['status']
                assert item['quad_image_px']==previous_item['quad_image_px']
                compared.append(Path(item['source']).name)
        summary['unchanged_detection_replay']=compared

    root=tk.Tk(); errors=[]
    root.report_callback_exception=lambda kind,value,trace:errors.append(f'{kind.__name__}: {value}')
    app=App(root,output_root=output/'界面结果',autostart=False)
    root.geometry('1320x820')
    try:
        app.set_report(report); root.update()
        for index,item in enumerate(payload['items']):
            app.show_index(index); root.update()
            case={'source':Path(item['source']).name,'status':item['status']}
            if not item.get('is_full_page_candidate'):
                assert not app.prepare_selection()
                assert app.selection is None
                assert str(app.save_selection_button['state'])=='disabled'
                case['mapping_rejected']=True; summary['cases'].append(case)
                continue
            assert app.prepare_selection(); root.update()
            w,h=app.selection.mapping.page_size
            view=app.page_canvas.transform
            for event,point in (('<ButtonPress-1>',view.to_view((.22*(w-1),.30*(h-1)))),
                                ('<B1-Motion>',view.to_view((.74*(w-1),.48*(h-1)))),
                                ('<ButtonRelease-1>',view.to_view((.74*(w-1),.48*(h-1))))):
                app.page_canvas.event_generate(event,x=round(point[0]),y=round(point[1])); root.update()
            assert app.selection.roi is not None
            app.selection.roi_source='scripted_gui_event_not_user'
            selected=app.selection.image_points().copy()
            app.save_selection_button.invoke()
            wait_for(root,lambda:not app.selection_saving)
            saved=app.last_selection_output
            assert saved is not None and (saved/'selection.json').is_file()
            restored=PaperSelection.load(saved/'selection.json')
            np.testing.assert_allclose(restored.image_points(),selected,atol=1e-7)
            record=json.loads((saved/'selection.json').read_text(encoding='utf-8'))
            x0,y0,x1,y1=record['roi']['crop_box_page_px_xyxy_exclusive']
            np.testing.assert_array_equal(read_image(saved/'roi.png'),restored.rectified[y0:y1,x0:x1])
            app.load_document(saved/'selection.json'); root.update()
            assert app.selection.roi is not None
            if not (output/'gui-selection.png').exists():
                root.update(); time.sleep(.2); root.update()
                capture_window(root,output/'gui-selection.png')
            app.rotate_selection(); assert app.selection.roi is None
            case.update(export=str(saved.relative_to(ROOT)),replay_matched=True,
                        crop_pixels_matched=True,rotation_clears_roi=True)
            summary['cases'].append(case)
            app.set_report(report); root.update()
        assert not errors, errors
        summary['gui_callback_errors']=errors
    finally:
        app.close()

    after=snapshot_sources()
    assert before==after, '输入图片、归档、既有笔记或冻结检测器发生变化'
    summary['protected_files_unchanged']=True
    summary['protected_files_count']=len(before)
    summary['detector_sha256']=after['paper-vision/detector.py']
    summary['code_sha256']=hashes(sorted((ROOT/'paper-vision').glob('*.py')))
    summary['source_sha256']=hashes(sources)
    summary['passed']=True
    summary['remaining']=['用户亲自选题验收','补完全无纸实拍样本','云端负责人确认位置接口',
                          '实时相机、X5与真实投影尚未验证']
    write_json(output/'verification.json',summary)
    return summary


def main():
    name='坐标闭环验证-'+datetime.now().astimezone().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:4]
    output=ROOT/'检测结果'/name
    try:
        summary=verify(output)
        print(json.dumps({'passed':summary['passed'],'cases':len(summary['cases']),
                          'verification':str(output/'verification.json')},ensure_ascii=False))
        return 0
    except Exception as error:
        output.mkdir(parents=True,exist_ok=True)
        write_json(output/'failure.json',{'passed':False,'error':f'{type(error).__name__}: {error}'})
        raise


if __name__=='__main__': raise SystemExit(main())
