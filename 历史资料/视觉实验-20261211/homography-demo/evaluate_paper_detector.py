"""离线巡检：旧算法 vs 新候选，粗人工标注只用于评分；其余图片不冒称正确。

python -X utf8 evaluate_paper_detector.py --batch <batch.json> --output <新目录>
结果逐图落盘，失败不删除；原算法、原图和标注均只读。
"""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import platform
import sys
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from paper_mapping.detection import detect_paper
from paper_mapping.review import ReviewBatch, load_manifest
from paper_mapping.session import read_image

HERE=Path(__file__).resolve().parent
REPO=HERE.parent


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def collect_photos(primary):
    paths=list(primary)
    paths+=sorted((REPO/'pic').glob('*.png'))
    paths+=sorted((REPO/'paper-bench/photos').glob('*.jpg'))
    paths+=[HERE/'photos'/f'{prefix}photo{i}.jpg' for prefix in ('','new_') for i in range(1,5)]
    unique={};duplicates=[]
    for path in paths:
        path=path.resolve()
        digest=sha(path)
        if digest in unique:
            if path!=unique[digest]:
                duplicates.append({'path':str(path),'same_bytes_as':str(unique[digest])})
        else:
            unique[digest]=path
    return list(unique.values()),duplicates


def area_iou(a,b):
    if a is None:
        return None
    a,b=np.asarray(a,np.float32),np.asarray(b,np.float32)
    inter,_=cv2.intersectConvexConvex(a,b)
    return float(inter/(cv2.contourArea(a)+cv2.contourArea(b)-inter))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--batch',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    output=args.output.resolve();output.mkdir(parents=True,exist_ok=False)
    manifest=args.batch.resolve()
    primary,_=load_manifest(manifest)
    batch=ReviewBatch(primary,manifest.parent/'annotations')
    if batch.saved_count!=len(primary) or batch.warnings:
        raise ValueError('人工标注未完整保存或有恢复警告')
    sources,duplicates=collect_photos(primary)
    sys.path.insert(0,str(REPO/'paper-bench'))
    import paper_bench as old
    protected=[manifest,Path(old.__file__),REPO/'paper-bench/ground_truth.json',
               HERE/'paper_mapping/detection.py',*sources,*manifest.parent.joinpath('annotations').glob('*/session.json')]
    hashes={str(p):sha(p) for p in protected}
    report={'schema':'paper-detector-evaluation/1','started_at':datetime.now().astimezone().isoformat(),
            'command':sys.argv,'environment':{'python':platform.python_version(),'opencv':cv2.__version__,'numpy':np.__version__},
            'protected_sha256':hashes,'duplicates':duplicates,'items':[],
            'development_note':'Five selected, development-used rough labels; remaining photos are inspection only, not independent test-set accuracy.',
            'orientation_note':'Clockwise geometric corners do not determine reading orientation.',
            'acceptance_amendment':'Photo 4 is partly outside the image. Require visible-region guard plus partial warning, not a claim of complete-page success.'}
    font=ImageFont.truetype('C:/Windows/Fonts/msyh.ttc',19)
    smallfont=ImageFont.truetype('C:/Windows/Fonts/msyh.ttc',15)
    statuses={'candidate_not_semantic_orientation':'候选，方向未识别','partial_page_needs_review':'近画框/部分可见，需人工确认'}
    sheets={}
    for part,paths in [('development',primary),('additional',[p for p in sources if p not in primary])]:
        cols=5 if part=='development' else 4
        rows=(len(paths)+cols-1)//cols
        sheets[part]=(Image.new('RGB',(cols*360,max(1,rows)*470+60),'#edf2f7'),paths,cols)
    for index,path in enumerate(sources):
        image=read_image(path)
        t0=time.perf_counter();result=detect_paper(image);new_ms=(time.perf_counter()-t0)*1000
        t0=time.perf_counter();old_error=None
        try:
            old_quad=old.text_refine(image)
        except Exception as exc:
            old_quad=None;old_error=f'{type(exc).__name__}: {exc}'
        old_ms=(time.perf_counter()-t0)*1000
        human=batch.get(primary.index(path)).corners if path in primary else None
        record={'image':str(path),'source_sha256':sha(path),'development_labeled':human is not None,
                'new':{'status':result.reason,'quad_image_px':None if result.quad is None else result.quad.tolist(),
                       'elapsed_ms':new_ms,'diagnostics':result.diagnostics},
                'old':{'status':'error' if old_error else 'not_detected' if old_quad is None else 'candidate',
                       'error':old_error,'quad_image_px':None if old_quad is None else np.asarray(old_quad).tolist(),'elapsed_ms':old_ms},
                'manual_quad':human,'new_area_iou':area_iou(result.quad,human) if human else None,
                'old_area_iou':area_iou(old_quad,human) if human else None,
                'manual_is_precision_ground_truth':False,'hardware_tested':False}
        report['items'].append(record)
        part='development' if human else 'additional';sheet,paths,cols=sheets[part]
        j=paths.index(path);x=(j%cols)*360;y=(j//cols)*470+60
        preview=ImageOps.contain(Image.fromarray(cv2.cvtColor(image,cv2.COLOR_BGR2RGB)),(344,350))
        d=ImageDraw.Draw(preview);scale=np.array([preview.width/image.shape[1],preview.height/image.shape[0]])
        for quad,color,width in [(old_quad,'#b68ae2',2),(human,'#18c76b',3),(result.quad,'#ff6424',3)]:
            if quad is not None:
                pts=[tuple(p) for p in np.asarray(quad)*scale];d.line(pts+[pts[0]],fill=color,width=width)
        sheet.paste(preview,(x+(360-preview.width)//2,y+88))
        d=ImageDraw.Draw(sheet)
        d.text((x+8,y+2),path.name,font=smallfont,fill='#183348')
        d.text((x+8,y+25),statuses.get(result.reason,'未检出：'+result.reason),font=smallfont,fill='#a34400')
        d.text((x+8,y+48),('有粗人工标注' if human else '无本轮标注，不判正确')+f' · 新 {new_ms/1000:.2f}s',font=smallfont,fill='#183348')
        for key,(sheet,_,_) in sheets.items():
            ImageDraw.Draw(sheet).text((10,12),'橙＝新候选；紫＝旧候选；绿＝本轮人工粗框。出框不等于正确，部分出画不算整页成功。',font=font,fill='#183348')
            sheet.save(output/f'{key}-overview.png')
        (output/'results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
        # 一图一个记录，可据此打开任意图片预览，也方便中断后查到原始输出。
        (output/f'{index+1:02d}-{path.stem}.json').write_text(json.dumps(record,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
        print(f'{index+1}/{len(sources)} {path.name}: {result.reason}; IoU={record["new_area_iou"]}; old={record["old"]["status"]}',flush=True)
    for path,digest in hashes.items():
        if sha(path)!=digest:
            raise ValueError(f'受保护文件发生变化：{path}')
    report['protected_inputs_unchanged']=True
    report['counts']=dict(Counter(item['new']['status'] for item in report['items']))
    report['finished_at']=datetime.now().astimezone().isoformat()
    (output/'results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    # 预览不读取人工角点，更不把它们填入自动结果。
    preview={'schema':'paper-review/1','items':[{'image':str(p),'sha256':sha(p),
        'quad_image_px':report['items'][i]['new']['quad_image_px'],
        'status':report['items'][i]['new']['status'],'elapsed_ms':report['items'][i]['new']['elapsed_ms']}
        for i,p in enumerate(sources)]}
    (output/'preview.json').write_text(json.dumps(preview,ensure_ascii=False,indent=2),encoding='utf-8')
    print('OUTPUT:',output,flush=True)


if __name__=='__main__':
    main()
