"""Reproducible artificial coordinate fixtures; not experimental structures."""
from pathlib import Path
import hashlib
import json
import gemmi

ROOT = Path(__file__).resolve().parent
doc = gemmi.cif.Document()
block = doc.add_new_block('SYNTHETIC_PREPARATION_TEST')
block.set_pair('_entry.id', 'SYNTHETIC_PREPARATION_TEST')
block.set_pair('_struct.title', gemmi.cif.quote('Artificial filtering and identity fixture, not an experimental structure'))
entity = block.init_loop('_entity.', ['id', 'type'])
for row in [('1','polymer'),('2','non-polymer'),('3','non-polymer'),('4','water')]: entity.add_row(list(row))
poly = block.init_loop('_entity_poly.', ['entity_id', 'type', 'pdbx_strand_id'])
poly.add_row(['1', gemmi.cif.quote('polypeptide(L)'), gemmi.cif.quote('A,')])
seq = block.init_loop('_entity_poly_seq.', ['entity_id', 'num', 'mon_id', 'hetero'])
seq.add_row(['1','1','GLY','n'])
seq.add_row(['1','2','ALA','n'])
seq.add_row(['1','3','GLY','n'])
asym = block.init_loop('_struct_asym.', ['id','entity_id'])
for label,entity_id in [('X','1'),('Y','1'),('Q','1'),('L','2'),('M','3'),('W','4')]: asym.add_row([label,entity_id])
chem = block.init_loop('_chem_comp.', ['id','type','name'])
for comp,typ in [('GLY','L-peptide linking'),('ALA','L-peptide linking'),('LIG','non-polymer'),('ZN','non-polymer'),('HOH','non-polymer')]:
    chem.add_row([comp,gemmi.cif.quote(typ),gemmi.cif.quote('Synthetic '+comp)])
atom_type = block.init_loop('_atom_type.', ['symbol'])
for symbol in ['C','N','O','Zn']: atom_type.add_row([symbol])
conn = block.init_loop('_struct_conn.', ['id','conn_type_id','ptnr1_label_asym_id','ptnr1_label_seq_id','ptnr1_label_atom_id','ptnr2_label_asym_id','ptnr2_label_seq_id','ptnr2_label_atom_id'])
conn.add_row(['test_connection','metalc','X','1','CA','M','.','ZN'])
block.set_pair('_pdbx_struct_assembly.id', '1')
block.set_pair('_pdbx_struct_assembly_gen.assembly_id','1')
block.set_pair('_pdbx_struct_assembly_gen.oper_expression','1')
block.set_pair('_pdbx_struct_assembly_gen.asym_id_list', gemmi.cif.quote('X,Y,L,M,W,Q'))
block.set_pair('_test_annotation.note', gemmi.cif.quote('Must be listed as omitted; unvalidated custom source category'))
fields = ['group_PDB','id','type_symbol','label_atom_id','label_alt_id','label_comp_id','label_asym_id','label_entity_id','label_seq_id','pdbx_PDB_ins_code','Cartn_x','Cartn_y','Cartn_z','occupancy','B_iso_or_equiv','auth_seq_id','auth_comp_id','auth_asym_id','auth_atom_id','pdbx_PDB_model_num','pdbx_formal_charge','test_literal']
loop = block.init_loop('_atom_site.', fields)
serial = 0
base = [('X','A','101','GLY','1','1','A','N','.','1.00','N'),
        ('X','A','101','GLY','1','1','A','CA','A','0.65','C'),
        ('X','A','101','GLY','1','1','A','C','A','0.65','C'),
        ('X','A','101','GLY','1','1','A','CA','B','0.35','C'),
        ('X','A','101','GLY','1','1','A','C','B','0.35','C')]
for label,auth,num,comp,ent,seqid,ins,names in [('Y','A','9','ALA','1','2','?', ['N','CA','C']),('L','B','401','LIG','2','.','?', ['C1','O1']),('M','B','500','ZN','3','.','?', ['ZN']),('W','','601','HOH','4','.','?', ['O']),('Q','','-2','GLY','1','3','?', ['N','CA','C'])]:
    for name in names: base.append((label,auth,num,comp,ent,seqid,ins,name,'.','1.00','Zn' if name=='ZN' else name[0]))
for model in ['7','19']:
    for idx,(label,auth,num,comp,ent,seqid,ins,name,alt,occ,element) in enumerate(base):
        serial += 1
        x = '1.234567890123' if idx == 0 else f'{idx*1.3:.6f}'
        y = f'{(idx%3)*1.1:.6f}'
        z = '0.123456789012' if model=='7' else '9.123456789012'
        loop.add_row(['ATOM' if ent=='1' else 'HETATM', str(serial), element, name, alt, comp, label, ent, seqid, ins, x,y,z,occ,'20.123456',num,comp,gemmi.cif.quote(auth),name,model,'2' if comp=='ZN' else '?',gemmi.cif.quote('literal '+str(serial))])
(ROOT/'selection-complex.cif').write_text(doc.as_string(), encoding='utf8')
text=doc.as_string()
(ROOT/'equal-occupancy.cif').write_text(text.replace('0.65','0.50').replace('0.35','0.50'),encoding='utf8')
lines = []
for line in (ROOT.parent/'browser-fixtures/ter-altloc.pdb').read_text().splitlines():
    if line.startswith('ATOM  '):
        serial = (int(line[6:11])-1)%9+1
        line = line[:6]+f'{serial:5d}'+line[11:21]+' '+line[22:]
    lines.append(line)
(ROOT/'blank-duplicate-serial.pdb').write_text('\n'.join(lines)+'\n',encoding='utf8')
manifest={'description':'Artificial software fixtures, not experimental evidence', 'files':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(ROOT.iterdir()) if p.suffix in {'.cif','.pdb'}}}
(ROOT/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf8')
print(manifest)
