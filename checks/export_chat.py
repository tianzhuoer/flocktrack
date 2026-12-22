"""Run with .venv/bin/python checks/export_chat.py. No personal files or model calls."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import sys

import numpy as np
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from export_plan import chat_export

check=TestCase()
with TemporaryDirectory() as temp:
    root=Path(temp)
    source=root/'demo.ARW'
    source.write_bytes(b'fixture')
    class Store:
        batch='batch'
    job=dict(tab='tab',chat='one',target=1,scope='current',prefix='测试',dest=str(root/'输出'),naming='target')
    item=dict(target=1,frame=0,rect=[0,0,30,20])
    def call(action,code=None,**extra):
        return chat_export(dict(job,action=action,code=code,**extra),{'current':[item]},[source],Store(),
                           lambda _:np.zeros((50,50,3),dtype=np.uint8))
    preview=call('preview')
    code=preview['preview']
    assert not Path(job['dest']).exists()
    for opts in [dict(chat='other'),dict(tab='other'),dict(target=2)]:
        with check.assertRaises(ValueError):
            call('confirm',code,**opts)
    item['rect'][2]=25
    with check.assertRaises(ValueError):
        call('confirm',code)
    assert not Path(job['dest']).exists()
    assert call('cancel',code)['cancelled']
    with check.assertRaises(ValueError):
        call('confirm',code)
    preview=call('preview')
    result=call('confirm',preview['preview'])
    assert result['path']==preview['path'] and result['count']==1
    path=Path(result['path'])/preview['examples'][0]
    assert path.name=='测试_目标01_demo.jpg'
    with Image.open(path) as image:
        assert image.size==(25,20)
    with check.assertRaises(ValueError):
        call('confirm',preview['preview'])
    assert len(list(Path(job['dest']).iterdir()))==1
    print('Export preview, isolation, stale plan, cancel, confirm and replay PASS')
