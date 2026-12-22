"""Local registration. All coordinates refer to the EXIF-oriented JPEG."""
import cv2 as cv
import numpy as np
from scipy.optimize import linear_sum_assignment
from PIL import Image, ImageOps

cv.setNumThreads(2)
OK = {'锚点', '成功'}


def read(path):
    with Image.open(path) as im:
        return np.array(ImageOps.exif_transpose(im).convert('RGB'))


def gray(rgb):
    return cv.cvtColor(rgb, cv.COLOR_RGB2GRAY)


def birds(g):
    # Broad, locally dark heads/bodies. Smooth away fine ripples and ignore long streaks.
    smooth = cv.GaussianBlur(g, (0, 0), 2)
    contrast = cv.subtract(cv.GaussianBlur(smooth, (0, 0), 11), smooth)
    background = np.median(smooth)
    spread = np.median(np.abs(smooth.astype(float)-background))
    mask = ((contrast > 8) & (smooth < background-max(19,2.8*spread))).astype('uint8')
    n, labels, stats, centers = cv.connectedComponentsWithStats(mask)
    idx = [i for i in range(1,n) if 12 <= stats[i,4] <= 3500
           and 3 <= stats[i,2] <= 128 and 3 <= stats[i,3] <= 80
           and 0.18 < stats[i,2]/stats[i,3] < 5.2]
    return centers[idx].astype('float32'), np.isin(labels,idx).astype('uint8')


def verify_seats(expected, labels, components, centers, limit, guided):
    """One occupied body per expected seat; allow its centroid to shift with pose."""
    if not len(centers): return {},np.array([])
    distances=np.linalg.norm(expected[:,None,:]-centers[None,:,:],axis=2)
    allowed=distances<=limit
    if guided:
        h,w=labels.shape
        for i,(px,py) in enumerate(expected):
            x,y=np.rint([px,py]).astype(int)
            radius=max(3,round(limit*.8))
            y0,y1=max(0,y-radius),min(h,y+radius+1)
            x0,x1=max(0,x-radius),min(w,x+radius+1)
            ys,xs=np.ogrid[y0:y1,x0:x1]
            patch=labels[y0:y1,x0:x1]
            touching=np.unique(patch[(xs-px)**2+(ys-py)**2<=radius**2])
            for label in touching[touching>0]:
                j=label-1
                # Bound tolerance even if several neighboring birds merge into one blob.
                span=min(2.2*limit,.5*np.hypot(*components[j,2:4])+radius)
                if distances[i,j]<=span: allowed[i,j]=True
    rows,cols=linear_sum_assignment(np.where(allowed,distances,1e8))
    return {i:j for i,j in zip(rows,cols) if allowed[i,j]},distances.min(axis=1)


def apply(m, pts):
    return np.asarray(pts) @ m[:,:2].T + m[:,2]


def sharp(g, mask):
    lap = cv.Laplacian(g, cv.CV_32F)
    values = lap[cv.dilate(mask,np.ones((7,7),np.uint8))>0]
    return float(np.mean(values**2)) if len(values) else 0.


def scene(g):
    small = cv.resize(g,(480,320),interpolation=cv.INTER_AREA)
    return small, cv.ORB_create(800).detectAndCompute(small,None)[1]


def similar(a,b):
    if cv.absdiff(a[0],b[0]).mean() < 26:
        return True
    if a[1] is None or b[1] is None:
        return False
    pairs=cv.BFMatcher(cv.NORM_HAMMING).knnMatch(a[1],b[1],k=2)
    return sum(len(p)==2 and p[0].distance < .76*p[1].distance for p in pairs)>=12


def geometry(m,w,h,seat):
    corners=apply(m,[[0,0],[w,0],[w,h],[0,h]])
    return dict(matrix=m.tolist(),quad=corners.tolist(),size=[w,h],
                seat=apply(m,[seat])[0].tolist() if seat is not None else None,
                localSeat=seat)


def aligned(rgb,r):
    return cv.warpAffine(rgb,np.float32(r['matrix']),tuple(r['size']),
                         flags=cv.INTER_LINEAR|cv.WARP_INVERSE_MAP)


def fit_scale_translation(src,dst):
    """Fit one positive scale and two offsets, rejecting moving features."""
    rng=np.random.default_rng(42)
    best=np.zeros(len(src),dtype=bool)
    for _ in range(350):
        i,j=rng.choice(len(src),2,replace=False)
        delta=src[i]-src[j]
        length=delta @ delta
        if length<144: continue
        scale=((dst[i]-dst[j]) @ delta)/length
        if not .45<scale<2.5: continue
        offset=dst[i]-scale*src[i]
        keep=np.linalg.norm(scale*src+offset-dst,axis=1)<=4
        if keep.sum()>best.sum(): best=keep
    if best.sum()<3: return None
    x,y=src[best],dst[best]
    xc=x-x.mean(axis=0)
    denom=(xc*xc).sum()
    if denom<72: return None
    scale=((y-y.mean(axis=0))*xc).sum()/denom
    if not .45<scale<2.5: return None
    tx,ty=y.mean(axis=0)-scale*x.mean(axis=0)
    return np.float64([[scale,0,tx],[0,scale,ty]])


def environment_features(g, rect=None):
    # Work at landscape scale, away from the flock's horizontal strip.
    ratio=min(1.,1500/max(g.shape))
    small=cv.resize(g,None,fx=ratio,fy=ratio,interpolation=cv.INTER_AREA)
    mask=None
    if rect is not None:
        _,y,_,h=rect
        mask=np.full(small.shape,255,np.uint8)
        margin=max(16,round(h*ratio*.3))
        mask[max(0,int(y*ratio)-margin):int((y+h)*ratio)+margin]=0
    keys,desc=cv.SIFT_create(nfeatures=1500,contrastThreshold=.025).detectAndCompute(small,mask)
    return np.float32([k.pt for k in keys]).reshape(-1,2),desc,ratio


def environment_transform(anchor, g):
    src,desc,ratio=anchor
    pts,other,factor=environment_features(g)
    if desc is None or other is None or min(len(desc),len(other))<12:
        return None
    matcher=cv.BFMatcher()
    reverse=matcher.match(other,desc)
    matches=[a for a,b in matcher.knnMatch(desc,other,k=2)
             if a.distance<.74*b.distance and reverse[a.trainIdx].trainIdx==a.queryIdx]
    if len(matches)<12: return None
    x=np.float32([src[m.queryIdx] for m in matches])
    y=np.float32([pts[m.trainIdx] for m in matches])
    model=fit_scale_translation(x,y)
    if model is None: return None
    residual=np.linalg.norm(apply(model,x)-y,axis=1)
    inliers=x[residual<2.5]
    if len(inliers)<max(12,.45*len(matches)): return None
    # A single moving vehicle or repeated crane detail is insufficient support.
    tiles=np.unique(np.floor(inliers/90).astype(int),axis=0)
    if len(tiles)<4 or np.max(np.ptp(inliers,axis=0))<240: return None
    model[:,:2]*=ratio/factor
    model[:,2]/=factor
    return model


class Anchor:
    def __init__(self,rgb,rect,seat=None,points=None):
        x,y,self.w,self.h=rect
        self.seat=seat
        g=gray(rgb)
        self.scene=scene(g)
        self.origin=(x,y)
        self.environment=environment_features(g,rect)
        self.patch=g[y:y+self.h,x:x+self.w]
        self.points,self.mask=birds(self.patch)
        if points is not None:
            selected = np.asarray(points, dtype=np.float32).reshape(-1, 2)
            if not np.isfinite(selected).all() or (selected < 0).any() or (selected >= [self.w,self.h]).any():
                raise ValueError("鸟位必须在锚点框内")
            self.points = selected
            self.mask = np.zeros_like(self.patch)
            for point in selected:
                cv.circle(self.mask, tuple(np.rint(point).astype(int)), 9, 1, -1)
        self.focus=sharp(self.patch,self.mask)
        self.base=geometry(np.float64([[1,0,x],[0,1,y]]),self.w,self.h,seat)
        self.base.update(status='锚点',present=True if seat else None)
        # Search with only bird-supported features from the anchor rectangle.
        self.sift=cv.SIFT_create(contrastThreshold=.012)
        self.keys,self.desc=self.sift.detectAndCompute(self.patch,self.mask)

    def locate(self,g):
        if self.desc is None or len(self.points)<2:
            return
        # Half-size target speeds full-field search. Anchor and target descriptors
        # are scale-invariant; avoid small-scale feature loss by using full resolution.
        k,d=self.sift.detectAndCompute(g,None)
        if d is None or len(d)<2:
            return
        matches=cv.FlannBasedMatcher(dict(algorithm=1,trees=4),dict(checks=80)).knnMatch(self.desc,d,k=2)
        good=[a for a,b in matches if a.distance < .83*b.distance]
        if len(good)<3:
            return
        src=np.float32([self.keys[a.queryIdx].pt for a in good])
        dst=np.float32([k[a.trainIdx].pt for a in good])
        return fit_scale_translation(src,dst)


    def coarse(self,g,scales=(.8,.9,1.,1.1,1.25)):
        # Coarse full-frame bird silhouette search also finds defocused frames.
        factor=min(.25, 100/max(self.w,self.h))
        small=cv.resize(g,None,fx=factor,fy=factor,interpolation=cv.INTER_AREA)
        darkness=cv.subtract(cv.GaussianBlur(small,(0,0),6),small)
        target=cv.GaussianBlur(np.maximum(darkness.astype('float32')-12,0),(0,0),1)
        best=(0,None)
        for scale in scales:
            size=(max(2,round(self.w*scale*factor)),max(2,round(self.h*scale*factor)))
            if size[0]>small.shape[1] or size[1]>small.shape[0]: continue
            template=cv.resize(self.mask.astype('float32'),size,interpolation=cv.INTER_AREA)
            template=cv.GaussianBlur(template,(0,0),1)
            if template.max()<.05: continue
            score=cv.matchTemplate(target,template,cv.TM_CCOEFF_NORMED)
            _,v,_,(x,y)=cv.minMaxLoc(score)
            if v>best[0]: best=v,np.float64([[scale,0,x/factor],[0,scale,y/factor]])
        return best[1] if best[0]>.64 else None

    def local_motion(self,g,prediction):
        # Measure residual movement on anchor birds after compensating for camera motion.
        margin=32
        w,h=self.w+2*margin,self.h+2*margin
        ref=cv.copyMakeBorder(self.patch,margin,margin,margin,margin,cv.BORDER_REPLICATE)
        transform=prediction.copy()
        transform[:,2]-=prediction[:,:2] @ [margin,margin]
        current=cv.warpAffine(g,transform,(w,h),flags=cv.INTER_LINEAR|cv.WARP_INVERSE_MAP,
                              borderMode=cv.BORDER_REPLICATE)
        p=(self.points+margin).astype(np.float32).reshape(-1,1,2)
        params=dict(winSize=(21,21),maxLevel=2)
        q,ok,_=cv.calcOpticalFlowPyrLK(ref,current,p,None,**params)
        back,rev,_=cv.calcOpticalFlowPyrLK(current,ref,q,None,**params)
        shift=(q-p).reshape(-1,2)
        valid=(ok.ravel()>0)&(rev.ravel()>0)&(np.linalg.norm((back-p).reshape(-1,2),axis=1)<2)
        valid &=np.linalg.norm(shift,axis=1)<margin
        if valid.sum()<2:return None
        median=np.median(shift[valid],axis=0)
        agree=valid&(np.linalg.norm(shift-median,axis=1)<5)
        if agree.sum()<max(2,int(valid.sum())//2+1):return None
        result=prediction.copy()
        result[:,2]+=prediction[:,:2] @ np.median(shift[agree],axis=0)
        return result

    def reference_only(self,status,reason):
        x,y=self.origin
        return dict(status=status,reason=reason+'；虚线为锚点原坐标参考框',referenceOnly=True,
                    cropBox=[x,y,x+self.w,y+self.h])

    def track(self,rgb):
        g=gray(rgb)
        if len(self.points)<2: return self.reference_only('点阵对不上','锚点内可分辨的鸟位少于两个')
        background=environment_transform(self.environment,g)
        guided=background is not None
        bird_match=False
        if guided:
            # Project the anchor onto the new frame. Search around this position
            # for independent flock motion, keeping the crop axes horizontal.
            m=background.copy()
            m[:,2]=apply(background,[self.origin])[0]
            scale=m[0,0]
            size=np.array([self.w,self.h])*scale
            pad=np.maximum(24,size*.28)
            low=np.maximum(0,np.floor(m[:,2]-pad)).astype(int)
            high=np.minimum(g.shape[::-1],np.ceil(m[:,2]+size+pad)).astype(int)
            prior=m.copy()
            flow=self.local_motion(g,m)
            if flow is not None:
                m=flow
                bird_match=True
            elif np.all(high-low>=16):
                local=self.coarse(g[low[1]:high[1],low[0]:high[0]],(scale,))
                if local is not None:
                    local[:,2]+=low
                    m=local
                    bird_match=True
        else:
            m=self.coarse(g)
            if m is None: m=self.locate(g)
        if m is None:
            if similar(self.scene,scene(g)): return self.reference_only('点阵对不上','未找到锚点鸟群')
            return dict(status='不再连续',reason='场景与锚点不同')
        r=geometry(m,self.w,self.h,self.seat)
        r['environmentGuided']=guided
        if guided:
            r['environmentBox']=geometry(prior,self.w,self.h,None)['quad']
        prefix='环境参照定位，' if guided else ''
        q=np.array(r['quad'])
        height,width=g.shape
        r['partial']=bool(np.any(q < 0) or np.any(q > [width,height]))
        left,top=np.maximum(np.floor(q[0]).astype(int),0)
        right,bottom=np.minimum(np.ceil(q[2]).astype(int),[width,height])
        if left>=right or top>=bottom:
            return dict(r,status='校验失败',reason='预计关注区完全在画面外')
        r['cropBox']=[int(v) for v in (left,top,right,bottom)]
        projected=apply(m,self.points)
        inside=np.all((projected>=0)&(projected<[width,height]),axis=1)
        expected=self.points[inside]
        if len(expected)<2:
            return dict(r,status='校验失败',reason='画面内可供校验的鸟位少于两个')
        crop=cv.warpAffine(g,m,(self.w,self.h),flags=cv.INTER_LINEAR|cv.WARP_INVERSE_MAP,
                           borderMode=cv.BORDER_REPLICATE)
        yy,xx=np.indices(crop.shape,dtype=np.float32)
        px=m[0,0]*xx+m[0,1]*yy+m[0,2]
        py=m[1,0]*xx+m[1,1]*yy+m[1,2]
        valid=(px>=0)&(px<=width-1)&(py>=0)&(py<=height-1)
        pts,mask=birds(crop)
        pts=np.asarray([pt for pt in pts if valid[tuple(np.rint(pt[::-1]).astype(int))]])
        mask[~valid]=0
        focus_mask=self.mask*valid
        clipped=valid.any() and np.mean(crop[valid]>=250)>.75
        if (not guided or bird_match) and not clipped and sharp(crop,focus_mask)<sharp(self.patch,focus_mask)*.24 and similar(self.scene,scene(g)):
            return dict(r,status='模糊',present=None,reason='关注区细节明显弱于锚点')
        # Validate at the proposed coordinates, without fitting or moving the box.
        limit=max(4,min(12,min(self.w,self.h)*.035))
        _,labels,components,centers=cv.connectedComponentsWithStats(mask)
        matches,dist=verify_seats(expected,labels,components[1:],centers[1:],limit,guided)
        count=len(matches)
        if count<max(2,len(expected)//2+1):
            r['expectedPoints']=apply(m,expected).tolist()
            r['observedPoints']=apply(m,pts.reshape(-1,2)).tolist()
            error=f'；最近鸟位偏差中位数 {np.median(dist)*m[0,0]:.1f} 像素' if len(pts) else ''
            return dict(r,status='校验失败',reason=prefix+f'仅 {count}/{len(expected)} 个鸟位吻合'+error)
        present=None
        if self.seat:
            x,y=np.rint(self.seat).astype(int)
            radius=max(4,round(limit*.65))
            present=bool(valid[min(y,self.h-1),min(x,self.w-1)] and mask[max(0,y-radius):y+radius+1,max(0,x-radius):x+radius+1].any())
            if not present and guided and valid[min(y,self.h-1),min(x,self.w-1)]:
                # A click can land on a light flank outside the current dark mask.
                # Carry occupancy only from a validated nearby anchor bird.
                j=int(np.argmin(np.linalg.norm(expected-self.seat,axis=1)))
                if j in matches and np.linalg.norm(expected[j]-self.seat)<=2*limit:
                    label=matches[j]+1
                    yy,xx=np.nonzero(labels==label)
                    present=bool(len(xx) and np.min((xx-x)**2+(yy-y)**2)<=(2*limit)**2)
        return dict(r,status='成功',present=present,reason=prefix+f'{count}/{len(expected)} 个鸟位吻合')
