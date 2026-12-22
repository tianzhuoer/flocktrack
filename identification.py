"""Preview locally, then submit the exact reviewed JPEG on explicit request."""
import base64
import hashlib
import io
import json
import time
from collections import OrderedDict
from functools import lru_cache
from threading import Lock

import exifread
import requests
from flask import jsonify, request
from PIL import Image


@lru_cache(maxsize=512)
def coordinates(path):
    with path.open('rb') as stream:
        tags = exifread.process_file(stream, details=False)
    result = {}
    try:
        for name, key, negative in [('Latitude','lat','S'),('Longitude','lng','W')]:
            d,m,s = [float(v) for v in tags['GPS GPS'+name].values]
            sign = -1 if str(tags['GPS GPS'+name+'Ref']).upper() == negative else 1
            result[key] = sign*(d+m/60+s/3600)
    except (KeyError,TypeError,ValueError,ZeroDivisionError):
        return {}
    return result


# 省级行政区。坐标是省会（直辖市、特别行政区取该市）城区参考点，不是省界中心。
# 经纬度来自公开地图用的城市坐标表；台北用同表中的台湾首府点。
PLACES = [
    {'name':'北京','py':'beijing','ini':'bj','capital':'北京','lat':39.911013,'lng':116.413554},
    {'name':'天津','py':'tianjin','ini':'tj','capital':'天津','lat':39.090908,'lng':117.205914},
    {'name':'河北','py':'hebei','ini':'hb','capital':'石家庄','lat':38.048684,'lng':114.520828},
    {'name':'山西','py':'shanxi','ini':'sx','capital':'太原','lat':37.876885,'lng':112.55706},
    {'name':'内蒙古','py':'neimenggu','ini':'nmg','capital':'呼和浩特','lat':40.847461,'lng':111.758518},
    {'name':'辽宁','py':'liaoning','ini':'ln','capital':'沈阳','lat':41.811339,'lng':123.438973},
    {'name':'吉林','py':'jilin','ini':'jl','capital':'长春','lat':43.82178,'lng':125.33017},
    {'name':'黑龙江','py':'heilongjiang','ini':'hlj','capital':'哈尔滨','lat':45.807782,'lng':126.542417},
    {'name':'上海','py':'shanghai','ini':'sh','capital':'上海','lat':31.236305,'lng':121.480237},
    {'name':'江苏','py':'jiangsu','ini':'js','capital':'南京','lat':32.064735,'lng':118.802891},
    {'name':'浙江','py':'zhejiang','ini':'zj','capital':'杭州','lat':30.280059,'lng':120.161693},
    {'name':'安徽','py':'anhui','ini':'ah','capital':'合肥','lat':31.82687,'lng':117.235447},
    {'name':'福建','py':'fujian','ini':'fj','capital':'福州','lat':26.080447,'lng':119.302938},
    {'name':'江西','py':'jiangxi','ini':'jx','capital':'南昌','lat':28.687675,'lng':115.864528},
    {'name':'山东','py':'shandong','ini':'sd','capital':'济南','lat':36.671627,'lng':117.001319},
    {'name':'河南','py':'henan','ini':'hn','capital':'郑州','lat':34.753488,'lng':113.631349},
    {'name':'湖北','py':'hubei','ini':'hb','capital':'武汉','lat':30.598428,'lng':114.311831},
    {'name':'湖南','py':'hunan','ini':'hn','capital':'长沙','lat':28.233971,'lng':112.945333},
    {'name':'广东','py':'guangdong','ini':'gd','capital':'广州','lat':23.135308,'lng':113.270793},
    {'name':'广西','py':'guangxi','ini':'gx','capital':'南宁','lat':22.823037,'lng':108.373351},
    {'name':'海南','py':'hainan','ini':'hn','capital':'海口','lat':20.050057,'lng':110.206424},
    {'name':'重庆','py':'chongqing','ini':'cq','capital':'重庆','lat':29.570997,'lng':106.557165},
    {'name':'四川','py':'sichuan','ini':'sc','capital':'成都','lat':30.576279,'lng':104.071216},
    {'name':'贵州','py':'guizhou','ini':'gz','capital':'贵阳','lat':26.652747,'lng':106.636816},
    {'name':'云南','py':'yunnan','ini':'yn','capital':'昆明','lat':24.885953,'lng':102.839667},
    {'name':'西藏','py':'xizang','ini':'xz','capital':'拉萨','lat':29.650088,'lng':91.121025},
    {'name':'陕西','py':'shaanxi','ini':'sn','alias':['sx','shanxi'],'capital':'西安','lat':34.347436,'lng':108.946306},
    {'name':'甘肃','py':'gansu','ini':'gs','capital':'兰州','lat':36.067312,'lng':103.840692},
    {'name':'青海','py':'qinghai','ini':'qh','capital':'西宁','lat':36.623477,'lng':101.784269},
    {'name':'宁夏','py':'ningxia','ini':'nx','capital':'银川','lat':38.492392,'lng':106.238976},
    {'name':'新疆','py':'xinjiang','ini':'xj','capital':'乌鲁木齐','lat':43.832806,'lng':87.623314},
    {'name':'台湾','py':'taiwan','ini':'tw','capital':'台北','lat':25.0308,'lng':121.5135},
    {'name':'香港','py':'xianggang','ini':'xg','capital':'香港','lat':22.281089,'lng':114.171994},
    {'name':'澳门','py':'aomen','ini':'am','capital':'澳门','lat':22.192961,'lng':113.549403},
]
PLACE_BY_NAME = {place['name']: place for place in PLACES}


def requested_place(data):
    if not isinstance(data, dict): return None
    name = data.get('place')
    if not isinstance(name, str): return None
    return PLACE_BY_NAME.get(name.strip())


def apply_location(gps, data):
    """照片自带坐标优先。没有时才采用名单里的省会坐标。"""
    if gps: return dict(gps), 'exif', None
    place = requested_place(data)
    if not place: return {}, None, None
    return {'lat': place['lat'], 'lng': place['lng']}, 'manual', place['name']


def remembered(db, key, choices):
    if not choices: return None
    row = db.execute('SELECT name FROM picks WHERE key=?', (key,)).fetchone()
    if row and any(item.get('name')==row[0] for item in choices):
        return row[0]
    return None


def configure(app,store,files,times,read):
    previews=OrderedDict()
    lock=Lock()
    with store.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS suggestions(key TEXT PRIMARY KEY, choices TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS picks(key TEXT PRIMARY KEY, name TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS submissions(stamp REAL)')

    @app.post('/identification/preview')
    def preview():
        data=request.get_json()
        item=store.export(str(data.get('key','')))
        if not item: return jsonify(error='当前截图不可用'),400
        frame,(left,top,right,bottom),_=item
        w,h=right-left,bottom-top
        seat=data.get('seat')
        if seat is not None:
            try:
                x,y=map(float,seat)
                if not (left<=x<right and top<=y<bottom): raise ValueError
                size=int(data['size'])
                if size<1: raise ValueError
            except (TypeError,ValueError,KeyError,OverflowError):
                return jsonify(error='目标位置或预览尺寸无效'),400
            width,height=min(size,w),min(size,h)
            left=max(left,min(right-width,round(x-width/2)))
            top=max(top,min(bottom-height,round(y-height/2)))
            right,bottom=left+width,top+height
        path=files[frame]
        rgb=read(path)
        if (right-left)*(bottom-top)>=rgb.shape[0]*rgb.shape[1]:
            return jsonify(error='请先画出局部关注区'),400
        buf=io.BytesIO()
        Image.fromarray(rgb[top:bottom,left:right]).save(buf,format='JPEG',quality=95)
        photo=buf.getvalue()
        meta,source,place_name=apply_location(coordinates(path), data)
        if times[path]: meta['observed_on']=times[path].date().isoformat()
        key=hashlib.sha256(photo+json.dumps(meta,sort_keys=True).encode()).hexdigest()
        with lock:
            previews[key]=(photo,meta)
            previews.move_to_end(key)
            if len(previews)>24: previews.popitem(last=False)
        with store.connection() as db:
            row=db.execute('SELECT choices FROM suggestions WHERE key=?',(key,)).fetchone()
            choices=json.loads(row[0]) if row else None
            pick=remembered(db, key, choices)
        return jsonify(id=key,jpeg=base64.b64encode(photo).decode(),width=right-left,height=bottom-top,
                       metadata=meta,locationSource=source,place=place_name,
                       choices=choices,pick=pick)

    @app.get('/identification/places')
    def place_list():
        return jsonify(places=PLACES),200,{'Cache-Control':'no-store'}

    @app.post('/identification/pick')
    def pick():
        data=request.get_json(silent=True) or {}
        key=str(data.get('id') or '')
        name=data.get('name')
        if not isinstance(name, str) or not name.strip():
            return jsonify(error='请选择一条建议'),400
        with store.connection() as db:
            row=db.execute('SELECT choices FROM suggestions WHERE key=?',(key,)).fetchone()
            if not row: return jsonify(error='请先取得这份截图的建议'),409
            choices=json.loads(row[0])
            match=next((item for item in choices if item.get('name')==name), None)
            if not match: return jsonify(error='这条不在当前建议里'),400
            db.execute('INSERT OR REPLACE INTO picks VALUES (?,?)',(key, name))
        return jsonify(choice=match)

    @app.post('/identification/suggest')
    def suggest():
        key=request.get_json().get('id')
        jwt=request.headers.get('Authorization','').strip()
        with lock,store.connection() as db:
            row=db.execute('SELECT choices FROM suggestions WHERE key=?',(key,)).fetchone()
            if row:
                choices=json.loads(row[0])
                return jsonify(choices=choices,pick=remembered(db, key, choices))
            if key not in previews: return jsonify(error='请重新打开截图预览'),409
            if not jwt: return jsonify(error='请先登录并填写账号令牌'),401
            now=time.time()
            db.execute('DELETE FROM submissions WHERE stamp<?',(now-86400,))
            count,last=db.execute('SELECT COUNT(*),MAX(stamp) FROM submissions').fetchone()
            if count>=10000 or (last is not None and now-last<1):
                return jsonify(error='已达到请求频率限制，请稍后重试'),429
            db.execute('INSERT INTO submissions VALUES (?)',(now,))
            db.commit()
            photo,meta=previews[key]
            try:
                response=requests.post('https://api.inaturalist.org/v2/taxa/suggest',
                    headers={'Authorization':jwt},files={'image':('crop.jpg',photo,'image/jpeg')},
                    data=dict(source='visual',locale='zh-CN',fields='taxon.name,taxon.preferred_common_name',**meta),
                    timeout=(5,30),allow_redirects=False)
                if response.status_code in (401,403): return jsonify(error='令牌无效、过期或账号无权访问，请重新登录'),401
                if response.status_code==429: return jsonify(error='iNaturalist 已限速，请稍后再试'),429
                response.raise_for_status()
                choices=[dict(zh=row['taxon'].get('preferred_common_name'),name=row['taxon']['name'])
                         for row in response.json()['results']]
            except (requests.RequestException,ValueError,TypeError,KeyError):
                return jsonify(error='未能取得 iNaturalist 建议，请稍后重试'),502
            db.execute('INSERT OR REPLACE INTO suggestions VALUES (?,?)',(key,json.dumps(choices)))
            return jsonify(choices=choices,pick=None)
