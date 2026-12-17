"""Prove acceptance detects poisoned output instead of only self-consistent reports."""
import copy
import hashlib
from pathlib import Path
import sys

import gemmi
import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from verify_preparation import DEFAULT,verify_coordinates,verify_csv
from engines.preparation.prepare import prepare_structure

@pytest.fixture(scope='module')
def delivered(tmp_path_factory):
    source=(ROOT/'tests/preparation-fixtures/selection-complex.cif').read_bytes()
    parameters={**DEFAULT,'model_ids':['7'],'component_kinds':['polymer','metal'],'altloc_policy':'highest_occupancy'}
    output=prepare_structure(source,'cif',parameters,tmp_path_factory.mktemp('verifier'))
    blobs={a['name']:a['content'] for a in output['artifacts']}
    verify_coordinates(source,'cif',parameters,blobs['prepared.cif'],output['report'])
    verify_csv(blobs['atom_changes.csv'],output['report'])
    return source,parameters,blobs,output['report']

@pytest.mark.parametrize('field',['Cartn_x','label_asym_id','auth_seq_id','label_alt_id','id','test_literal'])
def test_changed_coordinate_or_identity_rejected_even_after_rehash(delivered,field):
    source,parameters,blobs,original=delivered; report=copy.deepcopy(original)
    doc=gemmi.cif.read_string(blobs['prepared.cif'].decode());block=doc.sole_block()
    block.find_values('_atom_site.'+field)[0]='999' if field=='Cartn_x' else 'POISON'
    output=doc.as_string().encode();report['output']['sha256']=hashlib.sha256(output).hexdigest()
    with pytest.raises(AssertionError):verify_coordinates(source,'cif',parameters,output,report)

@pytest.mark.parametrize('field',['model_id','auth_seq_id','label_asym_id','serial','altloc','x'])
def test_poisoned_source_report_does_not_pass_against_original(delivered,field):
    source,parameters,blobs,original=delivered;report=copy.deepcopy(original)
    report['atoms'][0]['source'][field]=999 if field=='x' else 'POISON'
    with pytest.raises(AssertionError):verify_coordinates(source,'cif',parameters,blobs['prepared.cif'],report)

def test_modified_removal_reason_rejected(delivered):
    source,parameters,blobs,original=delivered;report=copy.deepcopy(original)
    next(row for row in report['atoms'] if row['action']=='removed')['reason']='wrong_reason'
    with pytest.raises(AssertionError):verify_coordinates(source,'cif',parameters,blobs['prepared.cif'],report)

def test_omitted_annotation_inventory_rejected(delivered):
    source,parameters,blobs,original=delivered;report=copy.deepcopy(original)
    report['annotations']=[row for row in report['annotations'] if row['category']!='_struct_conn.']
    with pytest.raises((AssertionError,KeyError)):verify_coordinates(source,'cif',parameters,blobs['prepared.cif'],report)

@pytest.mark.parametrize('category,column',[('_structuralab_source_atom.','source_serial'),('_structuralab_preparation.','source_sha256'),('_struct_asym.','entity_id'),('_entity_poly_seq.','num')])
def test_source_mapping_and_reference_corruption_rejected(delivered,category,column):
    source,parameters,blobs,original=delivered;report=copy.deepcopy(original)
    doc=gemmi.cif.read_string(blobs['prepared.cif'].decode());block=doc.sole_block()
    block.find_values(category+column)[0]='999'
    output=doc.as_string().encode();report['output']['sha256']=hashlib.sha256(output).hexdigest()
    with pytest.raises(AssertionError):verify_coordinates(source,'cif',parameters,output,report)

def test_csv_changed_coordinate_rejected(delivered):
    _,_,blobs,report=delivered
    poisoned=blobs['atom_changes.csv'].replace(b'1.234567890123',b'9.234567890123',1)
    assert poisoned!=blobs['atom_changes.csv']
    with pytest.raises(AssertionError):verify_csv(poisoned,report)

def test_csv_missing_source_row_rejected(delivered):
    _,_,blobs,report=delivered
    # CSV fields may contain quoted commas, but these fixtures have no embedded newlines.
    poisoned=b'\n'.join(blobs['atom_changes.csv'].splitlines()[:-1])+b'\n'
    with pytest.raises(AssertionError):verify_csv(poisoned,report)

@pytest.mark.parametrize('field,value',[('selected_label','B'),('scores',{'A':0.5,'B':0.5}),('shared_atom_count',0)])
def test_conformer_decision_metadata_checked_against_source(delivered,field,value):
    source,parameters,blobs,original=delivered;report=copy.deepcopy(original)
    report['conformer_decisions'][0][field]=value
    with pytest.raises(AssertionError):verify_coordinates(source,'cif',parameters,blobs['prepared.cif'],report)
