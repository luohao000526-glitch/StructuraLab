"""Actual HTTP/restart preparation acceptance, with an independent raw-coordinate oracle."""
from __future__ import annotations
from collections import Counter, defaultdict
import csv
import hashlib
import io
import json
import importlib.metadata
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import platform

import gemmi
import httpx
from manage import ROOT, port_busy

QA = ROOT / '.runtime' / ('preparation-qa-' + time.strftime('%Y%m%d-%H%M%S'))
ENV = {**os.environ, 'STRUCTURALAB_DATA_DIR': str(QA)}
DEFAULT = {'model_ids': None, 'chain_keys': None, 'component_kinds': ['polymer','ligand','metal','water'], 'comp_ids': None, 'altloc_policy': 'all', 'altloc_label': None}
NAMES = {'prepared.cif', 'preparation.json', 'atom_changes.csv', 'provenance.json'}
MIMES={'prepared.cif':'chemical/x-mmcif','preparation.json':'application/json','atom_changes.csv':'text/csv','provenance.json':'application/json'}
CSV_COLUMNS=['source_index','source_row','action','reason','chain_key','kind','model_id','auth_asym_id','label_asym_id','auth_seq_id','label_seq_id','insertion_code','comp_id','atom_name','altloc','serial','segment_index','x','y','z','output_atom_id']

def verify_sidecars(blobs, record, task, report):
    assert set(blobs)==NAMES
    assert task['status']=='completed' and task['error'] is None and task['logs']
    assert task['tool_id']=='structure_prepare' and task['tool_version']=='0.1.0'
    assert task['file_id']==record['id'] and task['project_id']==record['project_id']
    assert task['input_sha256']==record['sha256'] and task['reference_file_id'] is None
    assert task['parameters']==report['parameters']
    provenance=json.loads(blobs['provenance.json'])
    expected_input={'role':'primary','file_id':record['id'],**{k:record[k] for k in ('id','project_id','name','format','size','sha256','version','source_type')}}
    assert provenance['input']==expected_input and provenance['inputs']==[expected_input]
    assert task['inputs']==[{'role':'primary','file_id':record['id'],**{k:record[k] for k in ('sha256','name','format','version')}}]
    for key in ('task_id','tool_id','tool_version','parameters','created_at','started_at','finished_at'):
        assert provenance[key]==(task['id'] if key=='task_id' else task[key]),key
    for key in ('tool','conformer_decisions','annotations','limitations'):
        assert provenance[key]==report[key],key
    assert provenance['runtime_versions']=={'python':platform.python_version(),'gemmi':importlib.metadata.version('gemmi'),'biopython':importlib.metadata.version('biopython'),'structuralab':'0.7.0'}
    descriptors={name:{'name':name,'sha256':hashlib.sha256(content).hexdigest(),'size':len(content),'media_type':MIMES[name]} for name,content in blobs.items()}
    assert len(task['results'])==4 and {r['name'] for r in task['results']}==NAMES
    for result in task['results']:
        for key,wanted in descriptors[result['name']].items(): assert result[key]==wanted
        assert result['kind']==('provenance' if result['name']=='provenance.json' else 'result')
    assert len(provenance['artifacts'])==3
    assert {r['name'] for r in provenance['artifacts']}==NAMES-{'provenance.json'}
    for result in provenance['artifacts']: assert result==descriptors[result['name']]
    assert provenance['artifact']==provenance['artifacts'][0]
    verify_csv(blobs['atom_changes.csv'],report)

def verify_csv(content,report):
    reader=csv.DictReader(io.StringIO(content.decode('utf8')))
    assert reader.fieldnames==CSV_COLUMNS
    rows=list(reader); assert len(rows)==len(report['atoms'])
    for row,atom in zip(rows,report['atoms']):
        expected={key:atom.get(key,atom['source'].get(key)) for key in CSV_COLUMNS}
        expected['output_atom_id']=atom['output']['atom_id'] if atom['output'] else None
        expected={key:'' if v is None else str(v) for key,v in expected.items()}
        assert row==expected

def value(token):
    return None if token is None or gemmi.cif.is_null(token) else gemmi.cif.as_string(token)

def category(block, name):
    table = block.find_mmcif_category(name)
    return [{str(tag).split('.',1)[1].lower(): str(token) for tag, token in zip(table.tags,row)} for row in table]

def source_rows(content, fmt):
    """Read ONLY source fields; no application parser/preparation imports."""
    rows = []
    if fmt == 'cif':
        block = gemmi.cif.read_string(content.decode('utf8')).sole_block()
        entities = {value(r['id']): value(r['type']) for r in category(block,'_entity.')}
        for index, raw in enumerate(category(block, '_atom_site.'),1):
            v = {key: value(token) for key,token in raw.items()}
            comp = v.get('auth_comp_id') or v['label_comp_id']
            polymer = entities.get(v.get('label_entity_id')) == 'polymer'
            if not entities.get(v.get('label_entity_id')):
                polymer = v.get('label_seq_id') is not None or v.get('group_pdb') == 'ATOM'
            row = {'source_index':index, 'source_row':index, 'raw':raw,
                   'model_id':v.get('pdbx_pdb_model_num') or '1', 'auth_asym_id':v.get('auth_asym_id') or '',
                   'label_asym_id':v.get('label_asym_id'), 'auth_seq_id':v.get('auth_seq_id') or '',
                   'label_seq_id':v.get('label_seq_id'), 'insertion_code':v.get('pdbx_pdb_ins_code') or '',
                   'comp_id':comp, 'atom_name':v.get('auth_atom_id') or v['label_atom_id'],
                   'altloc':v.get('label_alt_id') or '', 'serial':v.get('id') or '', 'segment_index':0,
                   'element':v['type_symbol'].upper(), 'group_pdb':v.get('group_pdb'),
                   'occupancy':gemmi.cif.as_number(raw['occupancy']) if v.get('occupancy') is not None else None,
                   'b_factor':gemmi.cif.as_number(raw['b_iso_or_equiv']) if v.get('b_iso_or_equiv') is not None else None,
                   **{axis:gemmi.cif.as_number(raw['cartn_'+axis]) for axis in 'xyz'}, '_polymer':polymer}
            rows.append(row)
    else:
        assert fmt == 'pdb'
        model, segment = '1',0
        for line_no,line in enumerate(content.decode('utf8').splitlines(),1):
            record = line[:6].strip()
            if record == 'MODEL': model,segment = line[10:14].strip(),0
            elif record == 'TER': segment += 1
            elif record in {'ATOM','HETATM'}:
                row = {'source_index':len(rows)+1, 'source_row':line_no, 'raw':line,
                       'model_id':model,'auth_asym_id':line[21:22].strip(),'label_asym_id':None,
                       'auth_seq_id':line[22:26].strip(),'label_seq_id':None,'insertion_code':line[26:27].strip(),
                       'comp_id':line[17:20].strip(),'atom_name':line[12:16].strip(),'altloc':line[16:17].strip(),
                       'serial':line[6:11].strip(),'segment_index':segment,'element':line[76:78].strip().upper(),
                       'group_pdb':record,'occupancy':float(line[54:60]) if line[54:60].strip() else None,
                       'b_factor':float(line[60:66]) if line[60:66].strip() else None,
                       **dict(zip('xyz',(float(line[i:i+8]) for i in (30,38,46)))), '_polymer':record=='ATOM'}
                assert row['element'], 'Fixture oracle requires explicit source element'
                rows.append(row)
    residues = defaultdict(list)
    for row in rows:
        row['chain_key'] = json.dumps([row['model_id'],row['auth_asym_id'],row['label_asym_id'],row['segment_index']],separators=(',',':'),ensure_ascii=False)
        row['_site'] = tuple(row[k] for k in ('model_id','auth_asym_id','label_asym_id','auth_seq_id','label_seq_id','insertion_code','comp_id','segment_index'))
        residues[row['_site']].append(row)
    for group in residues.values():
        first=group[0]
        kind = 'water' if first['comp_id'].upper() in {'HOH','WAT','DOD','H2O','OH2','D2O'} else 'polymer' if first['_polymer'] else 'metal' if len({r['atom_name'] for r in group})==1 and all(gemmi.Element(r['element']).is_metal for r in group) else 'ligand'
        for row in group: row['kind']=kind
    return rows

def expected_rows(rows, parameters):
    selected=[]
    for row in rows:
        if parameters['model_ids'] is not None and row['model_id'] not in parameters['model_ids']: continue
        if parameters['chain_keys'] is not None and row['chain_key'] not in parameters['chain_keys']: continue
        if row['kind'] not in parameters['component_kinds']: continue
        if parameters['comp_ids'] is not None and row['comp_id'] not in parameters['comp_ids']: continue
        selected.append(row)
    if parameters['altloc_policy']=='all': return selected
    groups=defaultdict(list)
    for row in selected: groups[row['_site']].append(row)
    kept=set()
    for group in groups.values():
        alternatives=defaultdict(list)
        for row in group:
            if row['altloc']: alternatives[row['altloc']].append(row)
            else: kept.add(row['source_index'])
        if not alternatives: continue
        if parameters['altloc_policy']=='label': chosen=parameters['altloc_label']; assert chosen in alternatives
        else:
            scores={label:sum(r['occupancy'] for r in atoms)/len(atoms) for label,atoms in alternatives.items()}
            ordered=sorted(scores,key=scores.get,reverse=True)
            assert len(ordered)==1 or scores[ordered[0]]-scores[ordered[1]]>1e-6
            chosen=ordered[0]
        kept.update(row['source_index'] for row in alternatives[chosen])
    return [row for row in selected if row['source_index'] in kept]

def verify_coordinates(content, fmt, parameters, prepared, report):
    original=source_rows(content,fmt); expected=expected_rows(original,parameters)
    block=gemmi.cif.read_string(prepared.decode('utf8')).sole_block()
    actual=category(block,'_atom_site.')
    assert len(actual)==len(expected)>0
    assert len({value(row['id']) for row in actual})==len(actual)
    for source,out in zip(expected,actual):
        if fmt=='cif':
            # Every original column/token, including nulls, precision and unknown extra columns.
            for key,token in source['raw'].items(): assert out.get(key)==token, (source['source_index'],key,out.get(key),token)
        else:
            expected_fields={'group_pdb':source['group_pdb'],'type_symbol':source['element'], 'auth_asym_id':source['auth_asym_id'],
                             'auth_seq_id':source['auth_seq_id'],'auth_comp_id':source['comp_id'],'auth_atom_id':source['atom_name'],
                             'pdbx_pdb_model_num':source['model_id']}
            for key,wanted in expected_fields.items(): assert (value(out[key]) or '')==wanted,(key,wanted,out[key])
            assert (value(out['pdbx_pdb_ins_code']) or '')==source['insertion_code']
            assert (value(out['label_alt_id']) or '')==source['altloc']
            for axis in 'xyz': assert gemmi.cif.as_number(out['cartn_'+axis])==source[axis]
            for key,field in [('occupancy','occupancy'),('b_iso_or_equiv','b_factor')]:
                assert (None if value(out[key]) is None else gemmi.cif.as_number(out[key]))==source[field]
    # All coordinate identity references in the supported projection resolve.
    entities={value(r['id']) for r in category(block,'_entity.')}
    asym={value(r['id']):value(r['entity_id']) for r in category(block,'_struct_asym.')}
    comps={value(r['id']) for r in category(block,'_chem_comp.')}
    for row in actual:
        ent=value(row.get('label_entity_id')); label=value(row.get('label_asym_id'))
        if ent is not None: assert ent in entities
        if label is not None: assert label in asym and asym[label]==ent
        if comps: assert value(row['label_comp_id']) in comps
    for ent in asym.values(): assert ent in entities
    for row in category(block,'_entity_poly.'): assert value(row['entity_id']) in entities
    for row in category(block,'_entity_poly_seq.'): assert value(row['entity_id']) in entities
    seq_keys={(value(row['entity_id']),value(row['num']),value(row['mon_id'])) for row in category(block,'_entity_poly_seq.')}
    for row in actual:
        ent=value(row.get('label_entity_id')); seq=value(row.get('label_seq_id'))
        if ent is not None and seq is not None: assert (ent,seq,value(row['label_comp_id'])) in seq_keys
    alt_ids={value(row['id']) for row in category(block,'_atom_sites_alt.')}
    for row in actual:
        alt=value(row.get('label_alt_id'))
        if alt is not None: assert alt in alt_ids
    for name in ('_struct_conn.','_pdbx_struct_assembly.','_pdbx_struct_assembly_gen.','_test_annotation.'):
        assert not category(block,name), name
    assert report['input']['sha256']==hashlib.sha256(content).hexdigest()
    assert report['output']['sha256']==hashlib.sha256(prepared).hexdigest()
    assert report['output']['status']=='derived_coordinate_selection'
    assert report['parameters']==parameters
    metrics=report['metrics']
    assert metrics['input_atoms']==len(original) and metrics['output_atoms']==len(actual)
    assert metrics['removed_atoms']==len(original)-len(actual)
    assert metrics['input_models']==len({r['model_id'] for r in original})
    assert metrics['output_models']==len({r['model_id'] for r in expected})
    assert metrics['input_chains']==len({r['chain_key'] for r in original})
    assert metrics['output_chains']==len({r['chain_key'] for r in expected})
    kept={r['source_index'] for r in expected}
    candidates=expected_rows(original,{**parameters,'altloc_policy':'all','altloc_label':None})
    groups=defaultdict(list)
    for row in candidates: groups[row['_site']].append(row)
    decisions=report['conformer_decisions']
    expected_decisions={}
    if parameters['altloc_policy']!='all':
        for group in groups.values():
            alternatives=defaultdict(list)
            for row in group:
                if row['altloc']: alternatives[row['altloc']].append(row)
            if not alternatives: continue
            first=group[0]
            key=json.dumps([first[k] for k in ('model_id','auth_asym_id','label_asym_id','auth_seq_id','label_seq_id','insertion_code','comp_id','group_pdb','segment_index')],separators=(',',':'),ensure_ascii=False)
            selected={r['altloc'] for r in group if r['source_index'] in kept and r['altloc']}
            assert len(selected)==1
            scores={label:math.fsum(r['occupancy'] for r in atoms)/len(atoms) for label,atoms in alternatives.items()} if parameters['altloc_policy']=='highest_occupancy' else {}
            expected_decisions[key]={'chain_key':first['chain_key'],'selected_label':selected.pop(),'policy':parameters['altloc_policy'],'scores':scores,'shared_atom_count':sum(not r['altloc'] for r in group),'removed_atom_count':sum(r['source_index'] not in kept for r in group)}
    assert len(decisions)==len(expected_decisions)
    assert {d['residue_key'] for d in decisions}==set(expected_decisions)
    for decision in decisions:
        for key,wanted in expected_decisions[decision['residue_key']].items(): assert decision[key]==wanted,key
        assert decision['reason']
    assert len(report['atoms'])==len(original)
    actual_index=0
    for source,item in zip(original,report['atoms']):
        assert item['source_index']==source['source_index'] and item['source_row']==source['source_row']
        assert item['chain_key']==source['chain_key'] and item['kind']==source['kind']
        for field in ('model_id','auth_asym_id','label_asym_id','auth_seq_id','label_seq_id','insertion_code','comp_id','atom_name','altloc','serial','segment_index','x','y','z'):
            assert item['source'][field]==source[field],(field,item['source'][field],source[field])
        for field in ('occupancy','b_factor','element'): assert item['source'][field]==source[field]
        expected_raw={axis:source['raw']['cartn_'+axis] if fmt=='cif' else source['raw'][offset:offset+8].strip() for axis,offset in zip('xyz',(30,38,46))}
        assert item['source']['raw_coordinates']==expected_raw
        if source['source_index'] in kept:
            assert item['action']=='kept' and item['reason']=='selected' and item['output']['atom_id']==value(actual[actual_index]['id'])
            actual_index+=1
        else:
            assert item['action']=='removed' and item['output'] is None
            checks=[('model_ids','model_id','model_filtered'),('chain_keys','chain_key','chain_filtered'),('component_kinds','kind','component_kind_filtered'),('comp_ids','comp_id','comp_id_filtered')]
            reason=next((why for option,field,why in checks if parameters[option] is not None and source[field] not in parameters[option]),'altloc_filtered')
            assert item['reason']==reason
    annotation_map={row['category']:row for row in report['annotations']}
    assert len(annotation_map)==len(report['annotations'])
    if fmt=='cif':
        source_block=gemmi.cif.read_string(content.decode('utf8')).sole_block()
        for name in source_block.get_mmcif_category_names():
            annotation=annotation_map[name.lower()]
            assert annotation['input_rows']==len(category(source_block,name))
            assert annotation['output_rows']==len(category(block,name))
            assert annotation['action'] in {'retained','filtered','replaced','omitted'} and annotation['reason']
            if annotation['action']=='omitted': assert not category(block,name)
    else:
        record_counts=Counter(line[:6].strip() for line in content.decode('utf8').splitlines() if line.strip())
        for record,count in record_counts.items():
            annotation=annotation_map[record]; assert annotation['input_rows']==count and annotation['reason']
            assert annotation['action']=='replaced' if record in {'ATOM','HETATM','MODEL','ENDMDL','TER'} else annotation['action']=='omitted'
    source_map=category(block,'_structuralab_source_atom.')
    assert len(source_map)==len(expected)
    for row,source,output in zip(source_map,expected,actual):
        mapping={'output_atom_id':value(output['id']),'source_index':str(source['source_index']),'source_row':str(source['source_row']),
                 'source_serial':source['serial'],'source_model_id':source['model_id'],'source_auth_asym_id':source['auth_asym_id'],
                 'source_auth_seq_id':source['auth_seq_id'],'source_insertion_code':source['insertion_code'],
                 'source_segment_index':str(source['segment_index']),'source_chain_key':source['chain_key']}
        assert {key:value(token) for key,token in row.items()}==mapping
    info=category(block,'_structuralab_preparation.')
    assert len(info)==1 and value(info[0]['source_sha256'])==hashlib.sha256(content).hexdigest()
    assert value(info[0]['source_format'])==fmt and value(info[0]['tool_version'])=='0.1.0'
    # A second Gemmi structural reader must retain every coordinate row in the derived file.
    structure=gemmi.make_structure_from_block(block)
    assert sum(1 for model in structure for chain in model for residue in chain for atom in residue)==len(actual)
    return {'input_atoms':len(original),'kept_atoms':len(expected),'removed_atoms':len(original)-len(expected),'verified_source_fields':len(original)*17,'verified_output_rows':len(actual)}

def checked(response,status=200):
    assert response.status_code==status,(response.status_code,response.text[:2000])
    return response.json()

def command(action):
    subprocess.run([sys.executable,str(ROOT/'scripts/manage.py'),action],cwd=ROOT,env=ENV,check=True)

def wait(client,task_id):
    deadline=time.monotonic()+120
    while time.monotonic()<deadline:
        task=checked(client.get('/tasks/'+task_id))
        if task['status'] in {'completed','failed','cancelled','interrupted'}:
            assert task['status']=='completed',task
            return task
        time.sleep(.1)
    raise AssertionError('Preparation did not complete before acceptance deadline')

def main():
    if port_busy(3000) or port_busy(8000): raise SystemExit('Stop StructuraLab first; existing services not changed.')
    cases=[]; originals={}; saved={}; tasks={}
    command('start')
    report={'scope':'independent raw atom-coordinate/identity/reference checks plus actual HTTP/restart','qa_data_dir':str(QA),'cases':cases,'result':'running'}
    try:
        with httpx.Client(base_url='http://localhost:3000/api',timeout=60) as client:
            project=checked(client.post('/projects',json={'name':'Preparation scientific acceptance'}),201)
            def upload(path):
                content=path.read_bytes()
                record=checked(client.post('/files',data={'project_id':project['id']},files={'file':(path.name,content,'text/plain')}),201)
                originals[record['id']]=content
                return record
            paths=[ROOT/'tests/fixtures'/name for name in ('1CRN.pdb','1CRN.cif','1CA2.cif','1STP.cif','1D3Z.cif')]
            paths += [ROOT/'tests/preparation-fixtures/selection-complex.cif',ROOT/'tests/browser-fixtures/ter-altloc.pdb',ROOT/'tests/preparation-fixtures/blank-duplicate-serial.pdb']
            files={path.name:upload(path) for path in paths}
            scenarios=[('1CRN.pdb',{}),('1CRN.cif',{}),('1CA2.cif',{'component_kinds':['metal']}),('1STP.cif',{'comp_ids':['BTN']}),('1D3Z.cif',{'model_ids':['2']}),('selection-complex.cif',{}),('selection-complex.cif',{'model_ids':['7'],'component_kinds':['polymer','metal'],'altloc_policy':'highest_occupancy'}),('selection-complex.cif',{'model_ids':['19'],'chain_keys':[json.dumps(['19','A','X',0],separators=(',',':'))],'altloc_policy':'label','altloc_label':'B'}),('ter-altloc.pdb',{'model_ids':['7'],'altloc_policy':'label','altloc_label':'A'})]
            scenarios.append(('blank-duplicate-serial.pdb',{}))
            for name,change in scenarios:
                record=files[name]; parameters={**DEFAULT,**change}
                options=checked(client.get('/files/'+record['id']+'/preparation-options'))
                assert options['input']['sha256']==record['sha256']
                task=checked(client.post('/tasks',json={'tool_id':'structure_prepare','file_id':record['id'],'parameters':parameters}),202)
                task=wait(client,task['id']); tasks[task['id']]=task
                assert {r['name'] for r in task['results']}==NAMES
                blobs={}
                for artifact in task['results']:
                    response=client.get('/results/'+artifact['id']+'/raw'); assert response.status_code==200
                    blob=response.content; assert len(blob)==artifact['size'] and hashlib.sha256(blob).hexdigest()==artifact['sha256']
                    blobs[artifact['name']]=blob; saved[artifact['id']]=blob
                prep=json.loads(blobs['preparation.json'])
                checks=verify_coordinates(originals[record['id']],record['format'],parameters,blobs['prepared.cif'],prep)
                verify_sidecars(blobs,record,task,prep)
                prov=json.loads(blobs['provenance.json'])
                assert prov['task_id']==task['id'] and prov['tool_id']=='structure_prepare' and prov['tool_version']=='0.1.0'
                assert prov['input']['sha256']==record['sha256'] and prov['input']['file_id']==record['id']
                assert prov['parameters']==parameters and prep['input']['file_id']==record['id']
                derived_result=next(r for r in task['results'] if r['name']=='prepared.cif')
                parsed=checked(client.get('/results/'+derived_result['id']+'/structure'))
                assert parsed['source_type']=='derived' and parsed['result_id']==derived_result['id'] and parsed['task_id']==task['id']
                assert parsed['input_sha256']==derived_result['sha256'] and parsed['original_input_sha256']==record['sha256']
                assert parsed['summary']['atom_count']==checks['kept_atoms']
                cases.append({'file':name,'parameters':parameters,'task_id':task['id'],'checks':checks})
        command('stop'); command('start')
        with httpx.Client(base_url='http://localhost:3000/api',timeout=60) as client:
            for task_id,task in tasks.items(): assert checked(client.get('/tasks/'+task_id))==task
            for result_id,blob in saved.items(): assert client.get('/results/'+result_id+'/raw').content==blob
            for file_id,blob in originals.items(): assert client.get('/files/'+file_id+'/raw').content==blob
        report.update(result='passed',original_count=len(originals),task_count=len(tasks),artifact_count=len(saved),restart='All original bytes, complete task records/logs and result bytes retained')
        print(json.dumps(report,indent=2))
    finally:
        command('stop')
        (ROOT/'.runtime/preparation-smoke-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')

if __name__=='__main__': main()
