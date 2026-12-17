"""Real HTTP/restart view persistence; synthetic pixels, browser rendering tested in e2e."""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import time
from uuid import uuid4
import zlib

import httpx
from manage import ROOT, port_busy

QA=ROOT/'.runtime'/('views-qa-'+time.strftime('%Y%m%d-%H%M%S'))
ENV={**os.environ,'STRUCTURALAB_DATA_DIR':str(QA)}
NAMES={'view.png','view-state.json','provenance.json'}

def command(action):
    subprocess.run([sys.executable,str(ROOT/'scripts/manage.py'),action],cwd=ROOT,env=ENV,check=True)

def png_fixture(width=320,height=256):
    """A marked test pattern; never presented as a molecular image."""
    def chunk(name,content):
        return struct.pack('>I',len(content))+name+content+struct.pack('>I',zlib.crc32(name+content)&0xffffffff)
    rows=b''.join(b'\0'+bytes([y%256,127,211,255])*width for y in range(height))
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,6,0,0,0))+chunk(b'tEXt',b'Description\0Synthetic persistence fixture; not a molecular rendering')+chunk(b'IDAT',zlib.compress(rows))+chunk(b'IEND',b'')

def state_for(source,model,png):
    return {
        'schema_version':'1','app_version':'0.6.0','molstar_version':'5.13.1',
        'capture_id':str(uuid4()),'created_at':datetime.now(timezone.utc).isoformat(),
        'source':source,'model':{'id':model['model_id'],'index':model['index'],'atom_count':model['atom_count']},
        'display':{'representation':'ball-and-stick','color':'element-symbol','waters':True,'background':'#ffffff','polymer_fallback':False},
        'selection':{'index_semantics':'molstar-5.13.1-atomic-unit-order','atom_indices':list(range(min(3,model['atom_count']))),'count':min(3,model['atom_count']),'chain_key':None,'residue_key':None},
        'camera':{'mode':'perspective','fov':.7853981633974483,'position':[0,0,60],'up':[0,1,0],'target':[0,0,0],'radius':10,'radiusMax':20,'fog':50,'clipFar':True,'minNear':5,'minFar':0},
        'image':{'width':320,'height':256,'transparent':False,'mime_type':'image/png','sha256':hashlib.sha256(png).hexdigest()}}

def wait_task(client,task_id):
    deadline=time.monotonic()+45
    while time.monotonic()<deadline:
        task=client.get('/tasks/'+task_id).json()
        if task['status']=='completed': return task
        assert task['status'] not in {'failed','interrupted','cancelled'},task
        time.sleep(.1)
    raise AssertionError('Preparation task timeout')

def main():
    if port_busy(3000) or port_busy(8000): raise RuntimeError('Stop services before isolated view QA')
    QA.mkdir(parents=True,exist_ok=False)
    report={'scope':'Real HTTP and restart; image bytes are synthetic API fixtures, actual Molstar export validated separately in browser e2e','qa_data_dir':str(QA),'checks':[],'result':'running'}
    originals={}; saved={}; exports=[]; pending_task=None
    command('start')
    try:
        with httpx.Client(base_url='http://localhost:3000/api',timeout=45,trust_env=False) as client:
            assert client.get('/health').json()['version']=='0.7.0'
            pid=client.post('/projects',json={'name':'View export persistence QA'}).json()['id']
            other=client.post('/projects',json={'name':'Other project isolation QA'}).json()['id']
            sources=[]
            for name,index in [('1CRN.pdb',0),('1D3Z.cif',1),('selection-complex.cif',0)]:
                path=ROOT/'tests'/('preparation-fixtures' if name=='selection-complex.cif' else 'fixtures')/name
                content=path.read_bytes()
                response=client.post('/files',data={'project_id':pid},files={'file':(name,content)})
                assert response.status_code==201,response.text
                file=response.json();originals[file['id']]=content
                if name=='selection-complex.cif':
                    response=client.post('/tasks',json={'tool_id':'structure_prepare','file_id':file['id'],'parameters':{'model_ids':['19'],'chain_keys':['["19","A","X",0]'],'altloc_policy':'label','altloc_label':'B'}})
                    assert response.status_code==202,response.text
                    pending_task=wait_task(client,response.json()['id'])
                    result=next(r for r in pending_task['results'] if r['name']=='prepared.cif')
                    parsed=client.get('/results/'+result['id']+'/structure').json()
                    source={'kind':'prepared','project_id':pid,'file_id':file['id'],'result_id':result['id'],'task_id':pending_task['id'],'sha256':result['sha256'],'original_sha256':file['sha256'],'format':'cif','name':'prepared.cif'}
                else:
                    parsed=client.get('/files/'+file['id']+'/structure').json()
                    source={'kind':'original','project_id':pid,'file_id':file['id'],'result_id':None,'task_id':None,'sha256':file['sha256'],'original_sha256':file['sha256'],'format':file['format'],'name':name}
                sources.append((source,parsed['models'][index]))
            for source,model in sources:
                png=png_fixture(); state=state_for(source,model,png)
                data={'project_id':pid,'title':f"Synthetic persistence fixture {source['name']} / {model['model_id']}",'state':json.dumps(state)}
                response=client.post('/view-exports',data=data,files={'image':('view.png',png,'image/png')})
                assert response.status_code==201,response.text
                view=response.json(); assert view['state']==state and view['project_id']==pid
                assert view['source_kind']==source['kind'] and view['source_file_id']==source['file_id'] and view['source_result_id']==source['result_id']
                assert {a['name'] for a in view['artifacts']}==NAMES
                assert client.get('/view-exports/'+view['id'],params={'project_id':other}).status_code==404
                retry=client.post('/view-exports',data=data,files={'image':('view.png',png,'image/png')})
                assert retry.status_code in {200,201} and retry.json()['id']==view['id'],retry.text
                changed=client.post('/view-exports',data={**data,'title':'Changed capture title'},files={'image':('view.png',png,'image/png')})
                assert changed.status_code==409,changed.text
                exports.append(view)
                blobs={}
                for artifact in view['artifacts']:
                    path=f"/view-exports/{view['id']}/artifacts/{artifact['name']}"
                    response=client.get(path,params={'project_id':pid,'download':'true'})
                    assert response.status_code==200,response.text
                    assert 'attachment' in response.headers['content-disposition']
                    assert response.headers['content-type'].split(';')[0]==artifact['media_type']
                    assert len(response.content)==artifact['size'] and hashlib.sha256(response.content).hexdigest()==artifact['sha256']
                    assert client.get(path,params={'project_id':other}).status_code==404
                    saved[path]=response.content;blobs[artifact['name']]=response.content
                assert blobs['view.png']==png and json.loads(blobs['view-state.json'])==state
                provenance=json.loads(blobs['provenance.json'])
                assert provenance['capture_origin']=='client_molstar' and provenance['backend']=='browser'
                assert set(provenance['validation_scope'])=={'source_integrity','state_schema','selection_bounds','png_integrity'}
                assert provenance['capture_id']==state['capture_id']
                report['checks'].append({'source':source,'model':state['model'],'view_id':view['id'],'artifact_count':3,'idempotent_retry':True})
            assert len(client.get('/view-exports',params={'project_id':pid}).json())==3
            assert client.get('/view-exports',params={'project_id':other}).json()==[]
            first=client.get('/view-exports',params={'project_id':pid,'offset':0,'limit':1}).json()
            second=client.get('/view-exports',params={'project_id':pid,'offset':1,'limit':1}).json()
            assert len(first)==len(second)==1 and first[0]['id']!=second[0]['id']
        command('stop');command('start')
        with httpx.Client(base_url='http://localhost:3000/api',timeout=30,trust_env=False) as client:
            for view in exports:
                response=client.get('/view-exports/'+view['id'],params={'project_id':pid})
                assert response.status_code==200 and response.json()==view,response.text
            for path,content in saved.items(): assert client.get(path,params={'project_id':pid}).content==content
            for file_id,content in originals.items(): assert client.get('/files/'+file_id+'/raw').content==content
            assert client.get('/tasks/'+pending_task['id']).json()==pending_task
        report.update(result='passed',project_id=pid,original_count=len(originals),view_count=len(exports),artifact_count=len(saved),restart='All original bytes, view records, artifact bytes and source preparation task/logs unchanged')
        print(json.dumps(report,indent=2))
    finally:
        command('stop')
        (ROOT/'.runtime/view-exports-smoke-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')

if __name__=='__main__': main()
