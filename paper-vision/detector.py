"""整页候选检测（离线实验版）。不读取文件名、标注、A4 毫米或旧检测结果。

接口：BGR uint8 -> Detection；quad 为原图坐标，顺时针、从图像左上侧开始。
这是几何顺序，不代表识别了文字阅读方向；横放纸的语义朝向仍需使用者确认。
"""
from dataclasses import dataclass, field
from itertools import combinations
import math

import cv2
import numpy as np


@dataclass
class Detection:
    quad: np.ndarray | None
    reason: str
    diagnostics: dict = field(default_factory=dict)


def _order(q):
    q = np.asarray(q, dtype=float)
    center = q.mean(axis=0)
    q = q[np.argsort(np.arctan2(q[:, 1]-center[1], q[:, 0]-center[0]))]
    return np.roll(q, -int(np.argmin(q.sum(axis=1))), axis=0)


def _ink(gray):
    """汇总多个疏松文字区，避免只取面积最大的一个连通块。"""
    ink = 255-cv2.adaptiveThreshold(gray,255,cv2.ADAPTIVE_THRESH_GAUSSIAN_C,cv2.THRESH_BINARY,31,9)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(ink,8)
    good = np.zeros(n, np.uint8)
    area, width, height = stats[:,4],stats[:,2],stats[:,3]
    good[(area>=3)&(area<=260)&(width<=28)&(height<=28)] = 255
    good[0] = 0
    small = good[labels]
    merged = cv2.dilate(small,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(25,25)))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(merged,8)
    weight = np.zeros_like(small)
    regions = []
    region_ids=[]
    for i in range(1,n):
        x,y,w,h,_ = stats[i]
        mask = (labels[y:y+h,x:x+w]==i)&(small[y:y+h,x:x+w]>0)
        count = int(mask.sum())
        if count>=90 and min(w,h)>=30 and count/(w*h)<.30:
            weight[y:y+h,x:x+w][mask] = 255
            regions.append([int(x),int(y),int(w),int(h),count])
            region_ids.append(i)
    if regions:
        major=[r for r in regions if r[4]>=.08*max(r[4] for r in regions)]
        low=np.min([r[:2] for r in major],axis=0)
        high=np.max([[r[0]+r[2],r[1]+r[3]] for r in major],axis=0)
        pad=.10*(high-low)
        chosen=np.zeros(n,np.uint8)
        kept=[]
        for region_id,r in zip(region_ids,regions):
            center=np.array([r[0]+r[2]/2,r[1]+r[3]/2])
            if ((center>=low-pad)&(center<=high+pad)).all():
                chosen[region_id]=1;kept.append(r)
        weight=small*chosen[labels]
        regions=kept
    return weight,regions


def _segments(gray):
    """长线提供多个边界假设；不再把最早一道暗线直接判为纸边。"""
    h,w=gray.shape
    enhanced=cv2.createCLAHE(clipLimit=2,tileGridSize=(8,8)).apply(gray)
    edges=cv2.Canny(cv2.GaussianBlur(enhanced,(3,3),0),40,120)
    segments=[]
    lsd=cv2.createLineSegmentDetector(0)
    for channel in (gray,enhanced):
        raw=lsd.detect(channel)[0]
        if raw is not None:
            segments+=raw[:,0].tolist()
    hough=cv2.HoughLinesP(edges,1,np.pi/360,65,
                          minLineLength=int(.14*min(h,w)),maxLineGap=25)
    if hough is not None:
        segments+=hough[:,0].tolist()
    weak_edges=cv2.Canny(cv2.GaussianBlur(gray,(3,3),0),12,36)
    weak_lines=cv2.HoughLinesP(weak_edges,1,np.pi/360,60,
                              minLineLength=int(.14*min(h,w)),maxLineGap=35)
    if weak_lines is not None:
        segments+=weak_lines[:,0].tolist()
    edges=cv2.bitwise_or(edges,weak_edges)
    segments=sorted(segments,key=lambda s:-np.hypot(s[2]-s[0],s[3]-s[1]))[:800]
    records=[]
    for seg in segments:
        p=np.asarray(seg,float).reshape(2,2)
        delta=p[1]-p[0];length=np.linalg.norm(delta)
        if length<.08*min(h,w):
            continue
        normal=np.array([-delta[1],delta[0]])/length
        line=np.r_[normal,-normal@p[0]]
        angle=math.atan2(delta[1],delta[0])%np.pi
        duplicate=False
        for old in records:
            sign=1 if old['line'][:2]@normal>=0 else -1
            if abs(old['line'][:2]@normal)>.998 and abs(old['line'][2]-sign*line[2])<5:
                duplicate=True
                if length>old['length']:
                    old.update(line=line,length=length,angle=angle)
                break
        if not duplicate:
            records.append(dict(line=line,length=float(length),angle=angle))
    return sorted(records,key=lambda r:-r['length'])[:128],edges


def _pairs(records,angle,center,min_separation):
    # 两族直线允许透视引起的不平行，不把像素长宽比作为唯一验收标准。
    direction=np.array([np.cos(angle),np.sin(angle)])
    normal=np.array([-direction[1],direction[0]])
    family=[]
    for r in records:
        if abs(r['line'][:2]@normal)<np.cos(np.deg2rad(28)):
            continue
        line=r['line'].copy()
        if line[:2]@normal<0:
            line=-line
        offset=-(line[:2]@center+line[2])
        family.append((line,offset,r['length']))
    family=sorted(family,key=lambda f:-f[2])
    if family:
        # 保留位置多样性：密集表格/题目横线不能挤掉短一些的真正外边。
        low=min(f[1] for f in family);high=max(f[1] for f in family)
        bins={}
        for item in family:
            key=min(7,int((item[1]-low)/max(high-low,1e-9)*8))
            if len(bins.setdefault(key,[]))<3:
                bins[key].append(item)
        family=[item for items in bins.values() for item in items]
    pairs=[]
    for a,b in combinations(family,2):
        if abs(a[1]-b[1])<min_separation or a[0][:2]@b[0][:2]<np.cos(np.deg2rad(30)):
            continue
        a,b=sorted([a,b],key=lambda f:f[1])
        pairs.append((a[0],b[0]))
    return pairs


def _intersections(a,b):
    points=np.cross(a,b)
    valid=np.abs(points[...,2])>1e-6
    return points[...,:2]/np.where(valid,points[...,2],np.nan)[...,None]


def _quads(records,shape):
    h,w=shape;center=np.array([w/2,h/2])
    # 轴向与主方向各保留一组候选，兼顾倾斜纸，不按输入文件单独选参数。
    hist=np.zeros(18)
    for r in records:
        hist[int((r['angle']%(np.pi/2))/(np.pi/2)*18)%18]+=r['length']
    anchors=[0.0,float((np.argmax(hist)+.5)*np.pi/36)]
    result=[]
    for angle in anchors:
        a=_pairs(records,angle,center,.24*min(h,w))
        b=_pairs(records,angle+np.pi/2,center,.24*min(h,w))
        if not a or not b:
            continue
        a,b=np.asarray(a),np.asarray(b)
        q=np.stack([_intersections(a[:,None,0],b[None,:,0]),
                    _intersections(a[:,None,0],b[None,:,1]),
                    _intersections(a[:,None,1],b[None,:,1]),
                    _intersections(a[:,None,1],b[None,:,0])],axis=2).reshape(-1,4,2)
        finite=np.isfinite(q).all(axis=(1,2))
        # 轻微卷曲使外推直线交点略出画；只裁到可见图像，随后保留近边框警告。
        margin=.035*min(h,w)
        inside=(q>=-margin).all(axis=(1,2))&(q<=np.array([w-1+margin,h-1+margin])).all(axis=(1,2))
        area=np.abs(np.sum(q[:,:,0]*np.roll(q[:,:,1],-1,axis=1)-q[:,:,1]*np.roll(q[:,:,0],-1,axis=1),axis=1))/2
        length=np.linalg.norm(np.roll(q,-1,axis=1)-q,axis=2)
        aspect=np.maximum(length[:,0]+length[:,2],length[:,1]+length[:,3])/np.maximum(np.minimum(length[:,0]+length[:,2],length[:,1]+length[:,3]),1e-9)
        valid=finite&inside&(area>.13*h*w)&(area<.98*h*w)&(length.min(axis=1)>.20*min(h,w))&(aspect>1.08)&(aspect<2.3)
        for candidate in q[valid]:
            candidate=_order(np.clip(candidate,[0,0],[w-1,h-1]))
            if cv2.isContourConvex(candidate.astype(np.float32)):
                result.append(candidate)
    return result


def _score(q,gray,edge_distance,ink_small,lab=None):
    h,w=gray.shape
    mask=np.zeros(ink_small.shape,np.uint8)
    scale=np.array([mask.shape[1]/w,mask.shape[0]/h])
    cv2.fillConvexPoly(mask,np.rint(q*scale).astype(np.int32),1)
    coverage=float(np.sum(ink_small*mask)/max(ink_small.sum(),1e-9))
    if coverage<.985:
        return None
    supports=[];contrasts=[];border=[];material=[]
    for i in range(4):
        a,b=q[i],q[(i+1)%4]
        vector=b-a;length=np.linalg.norm(vector)
        inward=np.array([-vector[1],vector[0]])/length
        p=a+(b-a)*np.linspace(.06,.94,64)[:,None]
        def sample(array,points):
            return cv2.remap(array,points[:,0].astype(np.float32)[None,:],
                             points[:,1].astype(np.float32)[None,:],cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_REFLECT_101)[0]
        support=float((sample(edge_distance,p)<3.0).mean())
        contrast=float(np.median(sample(gray,p+inward*6).astype(float)-sample(gray,p-inward*6).astype(float)))
        supports.append(support);contrasts.append(contrast)
        if lab is not None:
            inside=np.mean([sample(lab,p+inward*j).astype(float) for j in (5,9,13)],axis=0)
            outside=np.mean([sample(lab,p-inward*j).astype(float) for j in (5,9,13)],axis=0)
            material.append(float(np.linalg.norm(np.median(inside-outside,axis=0))))
        d=np.minimum.reduce([p[:,0],p[:,1],w-1-p[:,0],h-1-p[:,1]])
        border.append(float((d<max(4,.025*min(h,w))).mean()))
    # 覆盖主要文字是必要但非充分条件；边缘连续性、纸内外差、图像裁边共同约束。
    visible=[v for v,b in zip(supports,border) if b<.85]
    if len(visible)<3 or min(visible)<.18 or np.mean(visible)<.42:
        return None
    area=cv2.contourArea(q.astype(np.float32))/(h*w)
    boundary=float(np.mean(supports)+.7*min(supports))
    vectors=np.roll(q,-1,axis=0)-q
    units=vectors/np.linalg.norm(vectors,axis=1)[:,None]
    opposite=[float(np.rad2deg(np.arccos(np.clip(abs(units[i]@units[i+2]),0,1)))) for i in (0,1)]
    perspective_penalty=sum((angle/20)**2 for angle in opposite)
    score=16*coverage+2.5*boundary+.025*sum(np.clip(contrasts,-80,35))-.6*area-2*sum(border)-1.2*perspective_penalty
    if material:
        # 黑色印刷线两侧仍是同一种纸；比较宽条带，减少把页眉线当外边。
        score+=.6*sum(np.minimum(np.array(material)/8,1))
    return dict(score=float(score),text_coverage=coverage,edge_support=supports,
                inward_brightness_contrast=contrasts,area_fraction=area,opposite_angle_degrees=opposite,
                frame_limited_sides=[i for i,b in enumerate(border) if b>.85],material_difference=material)


def _contour_quads(gray):
    """补充分段/轻微弯曲纸边：多亮度切片产生候选，不把阈值分割当结论。"""
    h,w=gray.shape
    otsu,_=cv2.threshold(gray,0,255,cv2.THRESH_BINARY+cv2.THRESH_OTSU)
    levels=np.unique(np.r_[otsu,np.percentile(gray,[20,35,50,65,80]),otsu+np.array([-20,-10,10,20])]).astype(int)
    candidates=[]
    for level in levels:
        mask=(gray>level).astype(np.uint8)*255
        mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((7,7),np.uint8))
        contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        for contour in sorted(contours,key=cv2.contourArea,reverse=True)[:3]:
            if not .13*h*w<cv2.contourArea(contour)<.98*h*w:
                continue
            hull=cv2.convexHull(contour)
            for eps in (.012,.025,.04):
                polygon=cv2.approxPolyDP(hull,eps*cv2.arcLength(hull,True),True)
                if len(polygon)==4:
                    candidates.append(_order(polygon[:,0]))
    return candidates


def detect_paper(image):
    """检测不改变输入；拒绝时带原因，分数是启发式排序，不是概率。"""
    if not isinstance(image,np.ndarray) or image.dtype!=np.uint8 or image.ndim!=3 or image.shape[2]!=3 or min(image.shape[:2])<32:
        raise ValueError('需要宽高至少32的 BGR uint8 三通道图像')
    original_h,original_w=image.shape[:2]
    scale=min(1.0,1100/max(original_h,original_w))
    working_size=(round(original_w*scale),round(original_h*scale))
    # 极端长宽比缩放后可能为零或小于后续文字核宽度；明确拒绝，不交给 OpenCV 崩溃。
    if min(working_size)<32:
        raise ValueError('图像长宽比过于极端，缩放后短边不足32像素')
    resized=cv2.resize(image,working_size,interpolation=cv2.INTER_AREA)
    h,w=resized.shape[:2]
    gray=cv2.cvtColor(resized,cv2.COLOR_BGR2GRAY)
    ink,regions=_ink(gray)
    diagnostics=dict(text_regions=regions,working_size=[w,h],version='joint-boundary-1')
    if ink.sum()<255*180:
        return Detection(None,'insufficient_text_evidence',diagnostics)
    records,edges=_segments(gray)
    lab=cv2.cvtColor(resized,cv2.COLOR_BGR2LAB)
    saturation=cv2.cvtColor(resized,cv2.COLOR_BGR2HSV)[:,:,1]
    quads=(_quads(records,gray.shape)+_contour_quads(gray)+
           _contour_quads(255-saturation)+_contour_quads(255-lab[:,:,2]))
    unique={}
    for q in quads:
        unique.setdefault(tuple(np.rint(q/4).astype(int).ravel()),q)
    quads=list(unique.values())
    diagnostics.update(line_count=len(records),candidate_count=len(quads))
    if not quads:
        return Detection(None,'no_page_boundary_candidates',diagnostics)
    distance=cv2.distanceTransform(255-edges,cv2.DIST_L2,3)
    ink_small=cv2.resize((ink>0).astype(np.float32),(max(1,w//8),max(1,h//8)),interpolation=cv2.INTER_AREA)
    ranked=[]
    for q in quads:
        stats=_score(q,gray,distance,ink_small)
        if stats is not None:
            ranked.append((stats['score'],q,stats))
    if not ranked:
        return Detection(None,'boundary_or_text_validation_failed',diagnostics)
    ranked.sort(key=lambda item:-item[0])
    # 昂贵的多通道条带比较只在领先候选上做，通信/GUI 不应被无界组合拖住。
    reranked=[]
    for _,q,_ in ranked[:64]:
        stats=_score(q,gray,distance,ink_small,lab)
        reranked.append((stats['score'],q,stats))
    ranked=sorted(reranked,key=lambda item:-item[0])
    _,q,stats=ranked[0]
    diagnostics.update(stats)
    diagnostics['top_candidates']=[dict(quad=(item[1]*[original_w/w,original_h/h]).tolist(),**item[2]) for item in ranked[:8]]
    reason='partial_page_needs_review' if stats['frame_limited_sides'] else 'candidate_not_semantic_orientation'
    return Detection(q*[original_w/w,original_h/h],reason,diagnostics)
