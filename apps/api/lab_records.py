"""Project-scoped saved comparison scenes and figure plates.

These endpoints reopen and package existing, validated artifacts. They never
submit an alignment task or read a path supplied by the caller.
"""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import json
import math
import sqlite3
from threading import BoundedSemaphore
from typing import Annotated, Literal
from uuid import uuid4
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZipInfo, ZIP_STORED

from fastapi import HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import Field, field_validator, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from .analysis import IntegrityError, verified_bytes, verified_result_bytes
from .store import now
from .limits import LAB_STATE_LIMIT
from .view_api import ARTIFACT_TYPES, verified_view_bytes
from .view_validation import Camera, Image, MAX_PNG_BYTES, MOLSTAR_VERSION, StrictModel, parse_state, uuid_string, validate_png

DB_SCHEMA=6
COMPARISON="structuralab/ca-comparison/v1"
PLATE="structuralab/figure-plate/v1"
TEMPLATES={"1x2":(1,2),"1x3":(1,3),"2x2":(2,2)}
METRICS=("aligned_length","rmsd_angstrom","recomputed_rmsd_angstrom","tm_score_mobile","tm_score_reference","sequence_identity")
SRC_IDS=("index","model_id","auth_asym_id","label_asym_id","auth_seq_id","label_seq_id","insertion_code","comp_id","selected_altloc")
CONVENTION="mobile to reference: column q = R*p + t; row-array q = p@R.T + t"
SVG="http://www.w3.org/2000/svg"

def _canonical(obj):
    return (json.dumps(obj,sort_keys=True,indent=2,ensure_ascii=False,allow_nan=False)+"\n").encode("utf-8")

def _json(text):
    def reject(value):
        raise ValueError("Forbidden nonfinite JSON value")
    return json.loads(text,parse_constant=reject)

def _hashed(data):
    return sha256(data).hexdigest()

def _label(value):
    value=value.strip()
    if not value or any(not character.isprintable() for character in value):
        raise ValueError("请输入非空的可显示标签。")
    return value

class ComparisonCapture(StrictModel):
    task_id: str
    title: Annotated[str,Field(min_length=1,max_length=120)]
    molstar_version: Literal["5.13.1"]
    camera: Camera
    show_mobile: bool
    show_reference: bool
    pair_index: Annotated[int,Field(ge=0,lt=5000)] | None
    image: Image

    @field_validator("task_id")
    @classmethod
    def key(cls,value):
        return uuid_string(value)

    @field_validator("title")
    @classmethod
    def title_label(cls,value):
        return _label(value)

    @model_validator(mode="after")
    def usable(self):
        if not self.show_mobile and not self.show_reference:
            raise ValueError("至少保留一条 Cα 轨迹可见。")
        return self

class PlateSlot(StrictModel):
    view_id: str
    label: Annotated[str,Field(min_length=1,max_length=12)]

    @field_validator("view_id")
    @classmethod
    def key(cls,value):
        return uuid_string(value)

    @field_validator("label")
    @classmethod
    def clean(cls,value):
        return _label(value)

class PlateDraft(StrictModel):
    title: Annotated[str,Field(min_length=1,max_length=120)]
    template: Literal["1x2","1x3","2x2"]
    slots: Annotated[list[PlateSlot],Field(min_length=2,max_length=4)]

    @field_validator("title")
    @classmethod
    def title_label(cls,value):
        return _label(value)

    @model_validator(mode="after")
    def exact_grid(self):
        rows,cols=TEMPLATES[self.template]
        if len(self.slots)!=rows*cols:
            raise ValueError("图件数必须与版式格数一致。")
        if len({slot.label for slot in self.slots})!=len(self.slots):
            raise ValueError("面板标签不能重复。")
        return self


def _result_bytes(store,item,max_size):
    if type(item["size"]) is not int or not 0<item["size"]<=max_size:
        raise IntegrityError("比对结果大小异常，无法存档。")
    return verified_result_bytes(store,item)


def _finite(value):
    return type(value) in (int,float) and math.isfinite(value)


def _alignment_facts(store,project,task_id,pair_index):
    with store.connect() as db:
        db.execute("BEGIN")
        task=db.execute("""SELECT id,project_id,status,tool_id,tool_version,parameters,created_at,finished_at
             FROM tasks WHERE id=? AND project_id=?""",(task_id,project)).fetchone()
        if task is None:
            raise HTTPException(404,"此项目中没有该历史比对任务。")
        if task["tool_id"]!="usalign_pairwise" or task["status"]!="completed":
            raise HTTPException(409,"只能保存已完成的 US-align 比对。")
        params=_json(task["parameters"])
        inputs={r["role"]:dict(r) for r in db.execute("""SELECT i.role,i.file_id,i.sha256,f.project_id,f.name,
                 f.version,f.format,f.size,f.sha256 AS current_sha
                 FROM task_inputs i JOIN files f ON f.id=i.file_id WHERE i.task_id=?""",(task_id,))}
        if set(inputs)!={"mobile","reference"} or any(f["project_id"]!=project or f["sha256"]!=f["current_sha"] or f["format"] not in ("pdb","cif") for f in inputs.values()):
            raise IntegrityError("双输入项目、文件版本或校验值不匹配。")
        rows={r["name"]:dict(r) for r in db.execute("""SELECT id,name,size,sha256,media_type FROM results
             WHERE task_id=? AND name IN ('alignment.json','overlay.cif','transform.json','residue_pairs.csv')""",(task_id,))}
    if set(rows)!={"alignment.json","overlay.cif","transform.json","residue_pairs.csv"}:
        raise IntegrityError("原比对结果不完整。")
    if any(type(f["size"]) is not int or not 0<f["size"]<=25*1024*1024 for f in inputs.values()):
        raise IntegrityError("比对输入不在可核验的大小范围内。")
    report=_json(_result_bytes(store,rows["alignment.json"],16*1024*1024))
    transform_file=_json(_result_bytes(store,rows["transform.json"],65536))
    _result_bytes(store,rows["overlay.cif"],8*1024*1024)
    _result_bytes(store,rows["residue_pairs.csv"],8*1024*1024)
    if report.get("schema_version")!="1" or report.get("selection_policy",{}).get("atom_selection")!="CA":
        raise IntegrityError("未知的比对记录或坐标口径。")
    sources={}
    for role, f in inputs.items():
        claim=report[role]
        if (claim["file_id"]!=f["file_id"] or claim["input_sha256"]!=f["sha256"]
            or claim["model_id"]!=params[role+"_model_id"] or claim["auth_asym_id"]!=params[role+"_auth_asym_id"]
            or type(claim["length"]) is not int or not 3<=claim["length"]<=5000):
            raise IntegrityError("历史报告与双输入或原模型、作者链不一致。")
        # Stream the original bytes for integrity; do not archive or expose them.
        verified_bytes(store,{**f,"id":f["file_id"]},prefix=0)
        sources[role] = {k:f[k] for k in ("file_id","name","version","format","sha256")} | {
            "model_id":claim["model_id"],"auth_asym_id":claim["auth_asym_id"],"selected_ca":claim["length"]}
    transform={key:report["transform"][key] for key in ("rotation","translation","convention")}
    matrix,t=transform["rotation"],transform["translation"]
    if (transform["convention"]!=CONVENTION or anything_different(transform,transform_file)
        or not (isinstance(matrix,list) and len(matrix)==3 and all(isinstance(a,list) and len(a)==3 and all(_finite(x) for x in a) for a in matrix))
        or not (isinstance(t,list) and len(t)==3 and all(_finite(x) for x in t))):
        raise IntegrityError("变换记录不一致。")
    if any(abs(sum(matrix[i][k]*matrix[j][k] for k in range(3))-(1.0 if i==j else 0.0))>1e-4
           for i in range(3) for j in range(3)):
        raise IntegrityError("保存的刚体旋转矩阵不是正交矩阵。")
    determinant=sum(matrix[0][i]*(matrix[1][(i+1)%3]*matrix[2][(i+2)%3]-matrix[1][(i+2)%3]*matrix[2][(i+1)%3]) for i in range(3))
    if abs(determinant-1)>1e-4:
        raise IntegrityError("保存的旋转矩阵不是合法三维旋转。")
    metrics={key:report["metrics"][key] for key in METRICS}
    if not all(_finite(x) for x in metrics.values()) or any(x<0 for x in metrics.values()) or any(metrics[k]>1 for k in ("tm_score_mobile","tm_score_reference","sequence_identity")):
        raise IntegrityError("比对指标无效。")
    pairs=report["pairs"]
    if (type(metrics["aligned_length"]) is not int or not 0<len(pairs)==metrics["aligned_length"]<=min(x["selected_ca"] for x in sources.values())
            or pair_index is not None and not 0<=pair_index<len(pairs)):
        raise IntegrityError("已选择的配对与历史记录不匹配。")
    selected=None
    if pair_index is not None:
        entry=pairs[pair_index]
        selected={role:{k:entry[role][k] for k in SRC_IDS if k in entry[role]} for role in ("mobile","reference")}
        if not all(type(selected[role].get("index")) is int and 1<=selected[role]["index"]<=sources[role]["selected_ca"] for role in selected):
            raise IntegrityError("选中配对的轨迹编号超出范围。")
        selected["distance_angstrom"]=entry["distance_angstrom"]
        if not _finite(selected["distance_angstrom"]) or selected["distance_angstrom"]<0:
            raise IntegrityError("选中配对距离无效。")
    tool=report["tool"]
    if tool.get("name")!="US-align":
        raise IntegrityError("未知的历史比对方法。")
    engine={key:tool[key] for key in ("name","version","executable_sha256") if key in tool}
    engine.update(wrapper_version=task["tool_version"])
    return {"analysis_task_id":task_id,"finished_at":task["finished_at"],"method":"US-align rigid selected Cα traces",
            "atom_scope":"derived_ca_trace_only","engine":engine,"sources":sources,
            "expected_overlay_atoms":sum(x["selected_ca"] for x in sources.values()),
            "stored_artifacts":rows,"metrics":metrics,"transform":transform,"selected_pair":selected,
            "limits":"M/R 链与残基编号是派生 Cα 轨迹；不外推到全原子、结合或功能。图像是浏览器渲染，跨显卡不保证像素一致。"}


def anything_different(expected,actual):
    return not isinstance(actual,dict) or any(key not in actual or value!=actual[key] for key,value in expected.items())


def _plate_sources(store,project,draft):
    anchors=[]; images=[]
    with store.connect() as db:
        db.execute("BEGIN")
        for slot in draft.slots:
            row=db.execute("""SELECT id,title,state,source_file_id FROM view_exports WHERE project_id=? AND id=?""",
                           (project,slot.view_id)).fetchone()
            if row is None:
                raise HTTPException(404,"存在不属于当前项目的图件。")
            art={item["name"]:dict(item) for item in db.execute("""SELECT id,name,size,sha256,media_type
                  FROM view_export_artifacts WHERE view_export_id=?""",(slot.view_id,))}
            if set(art)!=set(ARTIFACT_TYPES):
                raise IntegrityError("原图件的附件不完整。")
            state=parse_state(row["state"])
            if state.source.project_id!=project or state.source.file_id!=row["source_file_id"]:
                raise IntegrityError("原图件与项目或来源不匹配。")
            payload={name:verified_view_bytes(store,item) for name,item in art.items()}
            if payload["view-state.json"]!=row["state"].encode("utf-8") or art["view.png"]["sha256"]!=state.image.sha256:
                raise IntegrityError("原图件、状态或来源校验失败。")
            anchors.append({"view_id":row["id"],"title":row["title"],"label":slot.label,"width":state.image.width,"height":state.image.height,
                           "source_name":state.source.name,"source_file_id":state.source.file_id,"source_sha256":state.source.sha256,
                           "original_sha256":state.source.original_sha256,"source_kind":state.source.kind,
                           "image_sha256":art["view.png"]["sha256"],"state_sha256":art["view-state.json"]["sha256"],
                           "provenance_sha256":art["provenance.json"]["sha256"]})
            images.append(payload["view.png"])
    if sum(map(len,images))>20*1024*1024:
        raise IntegrityError("图版嵌入 PNG 合计上限为 20 MiB，请选更小的图件。")
    return anchors,images


def _svg(state,images):
    import base64
    rows,cols=TEMPLATES[state["draft"]["template"]]
    cw,ch=440,336
    outer,gap=22,20
    width,height=outer*2+cw*cols+gap*(cols-1),outer*2+ch*rows+gap*(rows-1)
    xml=ET.Element("svg",{"xmlns":SVG,"width":str(width),"height":str(height),"viewBox":f"0 0 {width} {height}","role":"img","aria-labelledby":"title"})
    ET.SubElement(xml,"title",{"id":"title"}).text=state["draft"]["title"]
    ET.SubElement(xml,"metadata").text=_canonical({"format":PLATE,"panels":state["panels"],
                      "source_images":"Embedded PNG bitmaps; labels and groups are vector elements."}).decode().strip()
    ET.SubElement(xml,"rect",{"width":str(width),"height":str(height),"fill":"#ffffff"})
    for n,(anchor,png) in enumerate(zip(state["panels"],images,strict=True)):
        x=outer+(n%cols)*(cw+gap)
        y=outer+(n//cols)*(ch+gap)
        group=ET.SubElement(xml,"g",{"id":f"panel-{n+1}","transform":f"translate({x} {y})"})
        ET.SubElement(group,"title").text=anchor["title"]
        ET.SubElement(group,"image",{"id":f"image-{n+1}","x":"0","y":"34","width":str(cw),
                         "height":str(ch-34),"preserveAspectRatio":"xMidYMid meet",
                         "href":"data:image/png;base64,"+base64.b64encode(png).decode("ascii")})
        ET.SubElement(group,"text",{"id":f"label-{n+1}","x":"6","y":"24","fill":"#16212b",
                       "font-family":"Arial, Microsoft YaHei, sans-serif","font-size":"22","font-weight":"600"}).text=anchor["label"]
    return ET.tostring(xml,encoding="utf-8",xml_declaration=True)


def register_lab_records(api,store,get_project):
    archiving=BoundedSemaphore(1)

    def _resolve(project,ident,kind=None,*,include_image=False):
        with store.connect() as db:
            columns="id,project_id,kind,title,created_at,task_id,descriptor,descriptor_sha256"
            if include_image:
                columns+=",image_png"
            row=db.execute(f"SELECT {columns} FROM lab_records WHERE id=? AND project_id=?",(ident,project)).fetchone()
        if row is None or kind is not None and row["kind"]!=kind:
            raise HTTPException(404,"此项目中没有该工作记录。")
        descriptor=row["descriptor"]
        if _hashed(descriptor.encode("utf-8"))!=row["descriptor_sha256"]:
            raise IntegrityError("保存的工作记录内容已损坏。")
        payload=_json(descriptor)
        if payload["format"]!=(COMPARISON if row["kind"]=="comparison" else PLATE):
            raise IntegrityError("不支持的工作记录版本。")
        return row,payload

    def _persist(project,kind,title,descriptor,task=None,png=None):
        ident=str(uuid4())
        when=now()
        content=_canonical(descriptor)
        if len(content)>262144:
            raise HTTPException(413,"工作记录超过大小限制。")
        with store.connect() as db:
            db.execute("INSERT INTO lab_records VALUES (?,?,?,?,?,?,?,?,?)",
                       (ident,project,kind,title,when,task,content.decode(),_hashed(content),png))
        return {"id":ident,"project_id":project,"kind":kind,"title":title,"created_at":when,"task_id":task,"descriptor":descriptor}

    def _comparison(project,ident):
        row,payload=_resolve(project,ident,"comparison",include_image=True)
        capture=ComparisonCapture.model_validate(payload["capture"])
        if row["task_id"]!=capture.task_id or _comparison_binding(project,capture)!=payload["binding"]:
            raise IntegrityError("已保存比较的绑定与现有任务或输入不一致。")
        png=row["image_png"]
        if not isinstance(png,bytes) or not 0<len(png)<=MAX_PNG_BYTES or _hashed(png)!=capture.image.sha256:
            raise IntegrityError("已保存的 Cα 图像损坏。")
        return row,payload,png

    def _comparison_binding(project,capture):
        # Persist only scoped provenance, never the report's raw alignment text.
        return _alignment_facts(store,project,capture.task_id,capture.pair_index)

    def _plate(project,ident):
        row,payload=_resolve(project,ident,"plate")
        draft=PlateDraft.model_validate(payload["draft"])
        anchors,images=_plate_sources(store,project,draft)
        if anchors!=payload["panels"]:
            raise IntegrityError("图版中的原图件或校验值已变化。")
        return row,payload,images

    @api.get("/api/projects/{project}/lab-records")
    def lab_history(project:str,kind:Literal["comparison","plate"],offset:int=Query(0,ge=0,le=100000)):
        get_project(project)
        with store.connect() as db:
            rows=db.execute("""SELECT id,project_id,kind,title,created_at,task_id FROM lab_records
                   WHERE project_id=? AND kind=? ORDER BY created_at DESC,id LIMIT 61 OFFSET ?""",(project,kind,offset)).fetchall()
        return {"records":[dict(row) for row in rows[:60]],"next_offset":offset+60 if len(rows)>60 else None}

    def _save_comparison(project,state,png):
        get_project(project)
        try:
            capture=ComparisonCapture.model_validate_json(state)
            try:
                validate_png(png,capture.image)
            except ValueError as exc:
                raise HTTPException(422,str(exc)) from exc
            binding=_comparison_binding(project,capture)
            return _persist(project,"comparison",capture.title,{"format":COMPARISON,"capture":capture.model_dump(),
                            "binding":binding,"capture_scope":"client_molstar_rendered_png; server validates PNG and archive input identity, not pixel geometry"},task=capture.task_id,png=png)
        except HTTPException:
            raise
        except IntegrityError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError,KeyError,RecursionError,OverflowError) as exc:
            raise HTTPException(422,"比较状态或原比对记录异常，未保存。") from exc

    @api.post("/api/projects/{project}/lab-comparisons",status_code=201)
    async def save_comparison(project:str,request:Request):
        form=await request.form(max_files=1,max_fields=1,max_part_size=LAB_STATE_LIMIT)
        try:
            if set(form)!={"state","image"} or len(form.multi_items())!=2:
                raise HTTPException(422,"比较保存仅接受 state 与 image。")
            state=form["state"]
            image=form["image"]
            if not isinstance(state,str) or not isinstance(image,UploadFile) or image.content_type!="image/png":
                raise HTTPException(422,"需要合法状态与 PNG。")
            png=await image.read(MAX_PNG_BYTES+1)
            if len(png)>MAX_PNG_BYTES:
                raise HTTPException(413,"PNG 超过 8 MiB。")
            return await run_in_threadpool(_save_comparison,project,state,png)
        finally:
            await form.close()

    @api.post("/api/projects/{project}/lab-plates",status_code=201)
    def save_plate(project:str,draft:PlateDraft):
        get_project(project)
        try:
            anchors,_=_plate_sources(store,project,draft)
            return _persist(project,"plate",draft.title,{"format":PLATE,"draft":draft.model_dump(),"panels":anchors})
        except (IntegrityError,ValueError,KeyError,TypeError) as exc:
            raise HTTPException(409,"不能核验已选原图件，图版未保存。") from exc

    @api.get("/api/projects/{project}/lab-records/{ident}")
    def lab_record(project:str,ident:str):
        try:
            item,_payload=_resolve(project,ident)
            row,state,_=(_comparison(project,ident) if item["kind"]=="comparison" else _plate(project,ident))
            return {**{key:row[key] for key in ("id","project_id","kind","title","created_at","task_id")},"descriptor":state}
        except (IntegrityError,ValueError,KeyError,TypeError,RecursionError) as exc:
            raise HTTPException(409,"工作记录或所依赖的源文件无法通过校验。") from exc

    @api.get("/api/projects/{project}/lab-records/{ident}/archive")
    def scene_archive(project:str,ident:str):
        if not archiving.acquire(blocking=False):
            raise HTTPException(503,"正在打包另一个记录，请稍候。")
        try:
            row,state,png=_comparison(project,ident)
            output=BytesIO()
            manifest={"record_id":row["id"],"title":row["title"],"created_at":row["created_at"],
                      "scope":"C-alpha overlay PNG and verified provenance; no original coordinates or sequences embedded.",**state}
            with ZipFile(output,"w") as archive:
                for name,blob in (("comparison.json",_canonical(manifest)),("derived-ca-overlay.png",png)):
                    item=ZipInfo(name,(1980,1,1,0,0,0));item.create_system=3;item.external_attr=0o100644<<16
                    archive.writestr(item,blob,compress_type=ZIP_STORED)
            return _file_response(output.getvalue(),"application/zip","ca-comparison",row["id"],"zip",True)
        except (IntegrityError,ValueError,KeyError,TypeError,RecursionError) as exc:
            raise HTTPException(409,"比较记录无法核验，未生成压缩包。") from exc
        finally:
            archiving.release()

    @api.get("/api/projects/{project}/lab-records/{ident}/image")
    def scene_image(project:str,ident:str):
        try:
            row,_,png=_comparison(project,ident)
            return _file_response(png,"image/png","derived-ca-overlay",row["id"],"png",False)
        except (IntegrityError,ValueError,KeyError,TypeError,RecursionError) as exc:
            raise HTTPException(409,"不能读取已保存的比较 PNG。") from exc

    @api.get("/api/projects/{project}/lab-records/{ident}/svg")
    def plate_svg(project:str,ident:str,download:bool=True):
        if not archiving.acquire(blocking=False):
            raise HTTPException(503,"正在输出另一个工作记录，请稍候。")
        try:
            row,state,images=_plate(project,ident)
            return _file_response(_svg(state,images),"image/svg+xml","figure-plate",row["id"],"svg",download)
        except (IntegrityError,ValueError,KeyError,TypeError,RecursionError) as exc:
            raise HTTPException(409,"图版文件校验失败。") from exc
        finally:
            archiving.release()


def _file_response(content,mime,stem,ident,ext,download):
    name=stem+"-"+_hashed(ident.encode())[:12]+"."+ext
    disposition="attachment" if download else "inline"
    return Response(content,media_type=mime,headers={"Content-Disposition":f'{disposition}; filename="{name}"',
                    "X-Content-SHA256":_hashed(content),"Cache-Control":"no-store"})

