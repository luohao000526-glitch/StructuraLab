"""Deterministic toy geometry only; no native aligner or actual project data."""
import hashlib
import json
from uuid import uuid4

from apps.api.lab_records import CONVENTION
from apps.api.store import now
from engines.alignment.usalign import _overlay

TOY = [(0.,0.,0.),(3.8,0.,0.),(5.0,3.6,0.),(7.5,4.0,2.9),(8.1,6.9,5.3),(11.7,7.2,6.1)]
SHIFT = [12., -4., 5.]

def raw_pdb(points, title="SYNTHETIC SOFTWARE TEST"):
    text=f"HEADER    {title}\n"
    for i,(x,y,z) in enumerate(points,1):
        text+=f"ATOM  {i:5d}  CA  GLY A{i:4d}    {x:8.3f}{y:8.3f}{z:8.3f}  1.00 20.00           C  \n"
    return (text+"TER\nEND\n").encode("ascii")

def upload_bytes(client, project, name, data):
    response=client.post("/api/files",data={"project_id":project},files={"file":(name,data)})
    assert response.status_code==201,response.text
    return response.json()

def seed_pair(client, project):
    mobiles=[tuple(v-d for v,d in zip(p,SHIFT)) for p in TOY]
    mobile=upload_bytes(client,project,"SYNTHETIC toy.pdb",raw_pdb(mobiles))
    reference=upload_bytes(client,project,"SYNTHETIC reference.pdb",raw_pdb(TOY))
    newer=upload_bytes(client,project,"SYNTHETIC toy.pdb",raw_pdb([(x,y,z+.7) for x,y,z in TOY]))
    store=client.app.state.store
    task=str(uuid4())
    tm=now()
    transform={"convention":CONVENTION,"rotation":[[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]],"translation":SHIFT}
    params={"mobile_model_id":"1","reference_model_id":"1","mobile_auth_asym_id":"A","reference_auth_asym_id":"A","atom_selection":"CA","alignment_mode":"rigid","altloc_policy":"highest_occupancy"}
    def selection(points):
        return [{"one_letter":"G","source":{"index":i,"model_id":"1","key":f"synthetic-{i}","auth_asym_id":"A","auth_seq_id":str(i),
                     "label_asym_id":None,"label_seq_id":None,"comp_id":"GLY","selected_altloc":"","insertion_code":"","segment_index":1,
                     **dict(zip("xyz",point))}} for i,point in enumerate(points,1)]
    selected={"mobile":selection(mobiles),"reference":selection(TOY)}
    report={"schema_version":"1","selection_policy":{"atom_selection":"CA"},"method":"Synthetic pre-existing task fixture; no native executable",
            "tool":{"name":"US-align","version":"synthetic prior result, not a tool run","executable_sha256":"0"*64},
            "metrics":{"aligned_length":len(TOY),"rmsd_angstrom":0.,"recomputed_rmsd_angstrom":0.,"tm_score_mobile":1.,"tm_score_reference":1.,"sequence_identity":1.},
            "transform":transform,"pairs":[{"mobile":m["source"],"reference":r["source"],"distance_angstrom":0.} for m,r in zip(selected["mobile"],selected["reference"])],
            "alignment":dict(mobile="G"*len(TOY),reference="G"*len(TOY),markers=":"*len(TOY)),
            "warnings":[],"limitations":["synthetic coordinates only"]}
    role_rows={"mobile":mobile,"reference":reference}
    for role,file in role_rows.items():
        report[role]={"file_id":file["id"],"input_sha256":file["sha256"],"model_id":"1","auth_asym_id":"A",
                      "length":len(TOY),"excluded_count":0}
    result_files={
        "alignment.json":(json.dumps(report).encode(),"application/json"),
        "transform.json":(json.dumps({**transform,"raw_usalign_matrix":"synthetic, not a native tool run"}).encode(),"application/json"),
        "overlay.cif":(_overlay({"selected":selected["mobile"]},{"selected":selected["reference"]},transform),"chemical/x-mmcif"),
        "residue_pairs.csv":(b"mobile_index,reference_index\n1,1\n2,2\n3,3\n4,4\n5,5\n6,6\n","text/csv")}
    ids={}
    with store.connect() as db:
        db.execute("""INSERT INTO tasks(id,project_id,file_id,tool_id,tool_version,input_sha256,parameters,status,created_at,started_at,finished_at)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(task,project,mobile["id"],"usalign_pairwise","0.1.0",mobile["sha256"],json.dumps(params),"completed",tm,tm,tm))
        for role,file in role_rows.items():
            db.execute("INSERT INTO task_inputs VALUES (?,?,?,?)",(task,role,file["id"],file["sha256"]))
        for name,(content,mime) in result_files.items():
            result=str(uuid4()); ids[name]=result
            store.result_path(result).write_bytes(content)
            db.execute("INSERT INTO results(id,task_id,name,size,sha256,kind,created_at,media_type) VALUES(?,?,?,?,?,?,?,?)",
                       (result,task,name,len(content),hashlib.sha256(content).hexdigest(),"report",tm,mime))
    return {"project":project,"task":task,"mobile":mobile,"reference":reference,"newer":newer,"results":ids}

