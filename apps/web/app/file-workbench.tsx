"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowDownToLine, ClipboardList, LoaderCircle } from "lucide-react";
import { scienceApi, taskDestination, taskLabels, toolLabels, type Navigate, type TaskState } from "./science-types";
import type { ProjectFile } from "./iteration-types";

type Artifact = {id?:string; name:string; size:number; sha256:string; media_type:string | null};
type LedgerItem =
  | {kind:"task"; id:string; tool_id:string; tool_version:string; status:TaskState; created_at:string; finished_at:string|null;
     inputs:{role:string;file_id:string;name:string;version:number;sha256:string;format:string}[]; results:Artifact[]; parameters:Record<string,unknown>; parameters_complete:boolean}
  | {kind:"view"; id:string; title:string; created_at:string; source_kind:string; source_result_id:string | null; artifacts:Artifact[]; capture_id:string}
  | {kind:"comparison"|"plate"; id:string; title:string; created_at:string; task_id:string|null; descriptor_sha256:string};
type LedgerResponse = {format:"structuralab/file-ledger/v1"; artifact_scope:string; file:Pick<ProjectFile,"id"|"project_id"|"name"|"version"|"format"|"sha256"|"size"|"source_type"|"created_at">; origin:unknown; entries:LedgerItem[]; next_offset:number|null};
const failure = (e:unknown, fallback:string) => e instanceof Error ? e.message : fallback;
const stamp = (value:string) => new Date(value).toLocaleString("zh-CN",{hour12:false});

function download(name:string,media:string,text:string) {
  const link=document.createElement("a");
  const url=URL.createObjectURL(new Blob([text],{type:media}));
  link.href=url;link.download=name;link.click();
  window.setTimeout(() => URL.revokeObjectURL(url),30000);
}

export function FileLedger({file,navigate}: {file:ProjectFile; navigate:Navigate}) {
  const [open,setOpen]=useState(false);
  return <details className="panel file-ledger" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary><ClipboardList size={15} aria-hidden="true" />此文件版本的结果与图件</summary>
    {open && <LedgerBody key={file.id} file={file} navigate={navigate} />}
  </details>;
}

function LedgerBody({file,navigate}: {file:ProjectFile; navigate:Navigate}) {
  const [page,setPage]=useState<LedgerResponse|null>(null);
  const [items,setItems]=useState<LedgerItem[]>([]);
  const [picked,setPicked]=useState<string[]>([]);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [offset,setOffset]=useState(0);
  const [retry,setRetry]=useState(0);
  useEffect(()=>{
    const request=new AbortController();
    setBusy(true);setError("");
    void scienceApi<LedgerResponse>("/projects/"+encodeURIComponent(file.project_id)+"/files/"+encodeURIComponent(file.id)+"/ledger?offset="+offset,{signal:request.signal})
      .then(data=>{
        if(request.signal.aborted)return;
        if(data.file.project_id!==file.project_id || data.file.id!==file.id || data.file.version!==file.version || data.file.sha256!==file.sha256) throw new Error("台账与所选文件版本不一致。");
        setPage(data);
        setItems(previous=>offset===0 ? data.entries : [...previous,...data.entries.filter(row=>!previous.some(item=>item.id===row.id && item.kind===row.kind))]);
      }).catch(e=>{if(!request.signal.aborted)setError(failure(e,"不能读取台账"));})
      .finally(()=>{if(!request.signal.aborted)setBusy(false);});
    return ()=>request.abort();
  },[file.id,file.project_id,file.version,file.sha256,offset,retry]);
  const chosen=(entry:LedgerItem)=>entry.kind+":"+entry.id;
  const selected=items.filter(item=>picked.includes(chosen(item)));
  return <div className="file-ledger-body" data-testid="file-ledger">
    <p>按文件 ID、版本及 SHA-256 关联。只导出已登记元数据，不打包坐标、序列或绝对路径。</p>
    {error && <p className="inline-error" role="alert">{error} <button type="button" className="text-button" onClick={()=>setRetry(x=>x+1)}>重试</button></p>}
    {busy && <p role="status">读取台账…</p>}
    {!items.length && !busy && !error && <p>此版本暂无关联的任务或图件。</p>}
    {items.length>0 && <ul className="ledger-list">{items.map(entry=>{
      const key=chosen(entry);
      const label=entry.kind==="task" ? toolLabels[entry.tool_id] || entry.tool_id : entry.title;
      const open=() => {
        if (entry.kind==="view") navigate("figures",{viewId:entry.id});
        else if (entry.kind==="comparison") navigate("alignment",{sceneId:entry.id});
        else if (entry.kind==="plate") navigate("figures",{plateId:entry.id});
        else if (entry.kind==="task") navigate(taskDestination(entry.tool_id),{fileId:file.id,taskId:entry.id});
      };
      return <li key={key}>
        <div className="ledger-row"><label><input aria-label={"勾选 "+label} type="checkbox" checked={picked.includes(key)} onChange={event=>setPicked(previous=>event.target.checked?[...previous,key]:previous.filter(x=>x!==key))} />{label}</label>
          <button type="button" className="text-button" aria-label={"打开 "+label} onClick={open}>打开</button></div>
        <small>{entry.kind==="view" ? "保存图件 · "+entry.artifacts.length+" 个附件" : entry.kind==="task" ? taskLabels[entry.status]+" · "+entry.results.length+" 个结果 · v"+entry.tool_version : entry.kind==="comparison" ? "保存的比较场景 · 派生 Cα" : "保存的图版 · SVG"} · {stamp(entry.created_at)}</small>
        {entry.kind==="task" && <small>{entry.inputs.map(input=>input.role+"："+input.name+" v"+input.version).join("；")}</small>}
      </li>;
    })}</ul>}
    {page?.next_offset != null && <button type="button" className="text-button" disabled={busy} onClick={()=>setOffset(page.next_offset!)}>读取更多记录</button>}
    <button type="button" className="button" disabled={!page || selected.length===0} onClick={()=>page&&download("StructuraLab-file-ledger.json","application/json",JSON.stringify({format:page.format,artifact_scope:page.artifact_scope,file:page.file,origin:page.origin,entries:selected},null,2)+"\n")}><ArrowDownToLine size={14} aria-hidden="true" />导出所选台账 {selected.length}</button>
  </div>;
}

type Chain = {key:string; model_id:string; auth_asym_id:string; label_asym_ids:string[]; atom_count:number; residue_count:number};
type IntakeRow = {file:{id:string; name:string; version:number;format:string;sha256:string;size:number;source_type:string};status:string;message?:string;
  model_count?:number;atom_record_count?:number;chain_records_total?:number;source_declared_missing_rows?:number|null;chain_preview_truncated?:boolean;chains?:Chain[];parser_version?:string};
type IntakeData = {format:"structuralab/intake-qc/v1";rows:IntakeRow[];scope:"metadata_and_parse_only"};
const qcLabel:Record<string,string>={parsed:"解析成功",integrity_error:"完整性异常",parse_error:"解析失败",budget_exceeded:"超本批额度",unsupported_format:"不支持此格式"};

function csvCell(value:unknown) {
  let s=value===undefined || value===null ? "" : String(value);
  // Spreadsheet consumers may evaluate formula-like text. Treat labels as text.
  if (typeof value==="string" && /^[\s\u0000-\u001f]*[=+\-@]/.test(s)) s="'"+s;
  return '"'+s.replace(/"/g,'""')+'"';
}
function qcCsv(rows:IntakeRow[]) {
  const header=["file_id","name","version","format","sha256","status","parser","models","atom_records","chain_records","source_declared_missing_rows","chain_preview_truncated","model_id","chain_key","author_chain","label_chains_json","chain_atoms","chain_residues","note"];
  const body=rows.flatMap(row=>{
    const common=[row.file.id,row.file.name,row.file.version,row.file.format,row.file.sha256,row.status,row.parser_version,
      row.model_count,row.atom_record_count,row.chain_records_total,row.source_declared_missing_rows,row.chain_preview_truncated];
    return row.chains?.length ? row.chains.map(c=>[...common,c.model_id,c.key,c.auth_asym_id,JSON.stringify(c.label_asym_ids),c.atom_count,c.residue_count,row.message]) : [[...common,"","","","","","",row.message]];
  });
  return "\ufeff"+[header,...body].map(row=>row.map(csvCell).join(",")).join("\r\n")+"\r\n";
}

export function IntakeQC({projectId,files}: {projectId:string;files:ProjectFile[]}) {
  const [open,setOpen]=useState(false);
  return <details className="panel intake-qc" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>批量导入体检</summary>
    {open && <IntakeBody key={projectId} projectId={projectId} files={files} />}
  </details>;
}
function IntakeBody({projectId,files}:{projectId:string;files:ProjectFile[]}) {
  const [chosen,setChosen]=useState<string[]>([]);
  const [result,setResult]=useState<IntakeData|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const active=useRef<AbortController|null>(null);
  const structures=files.filter(file=>file.format==="pdb" || file.format==="cif");
  useEffect(()=>()=>active.current?.abort(),[]);
  async function run(){
    if(!chosen.length || active.current || !projectId)return;
    const request=new AbortController();
    active.current=request;setBusy(true);setError("");setResult(null);
    try{
      const data=await scienceApi<IntakeData>("/projects/"+encodeURIComponent(projectId)+"/intake-qc",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({file_ids:chosen}),signal:request.signal});
      if(request.signal.aborted)return;
      if(data.rows.length!==chosen.length || data.rows.some((row,i)=>row.file.id!==chosen[i])) throw new Error("结果与所选版本不一致。");
      setResult(data);
    }catch(e){if(!request.signal.aborted)setError(failure(e,"体检未完成。"));}
    finally{if(active.current===request)active.current=null;if(!request.signal.aborted)setBusy(false);}
  }
  return <div className="intake-qc-body" data-testid="intake-qc">
    <p>核对原始字节，解析模型与链编号。缺失行只按源文件声明统计；不评判结构质量，也不改写原件。每批最多 12 份、单份 8 MiB、累计 24 MiB。</p>
    {!structures.length ? <p>添加 PDB 或 mmCIF 文件后可体检。</p> : <fieldset disabled={busy} className="qc-picker"><legend>选择坐标文件版本</legend><div className="qc-file-scroll">
      {structures.map(item=><label key={item.id}><input type="checkbox" checked={chosen.includes(item.id)} disabled={!chosen.includes(item.id)&&chosen.length>=12} onChange={e=>{setResult(null);setChosen(previous=>e.target.checked?[...previous,item.id]:previous.filter(v=>v!==item.id));}} />{item.name} · v{item.version}</label>)}</div>
    </fieldset>}
    <button type="button" className="button" disabled={!chosen.length||busy} onClick={()=>void run()}>{busy?<LoaderCircle className="spin" size={15} aria-hidden="true" />:null}{busy?"体检中…":"体检所选文件"}</button>
    {error && <p className="inline-error" role="alert">{error}</p>}
    {result && <section className="qc-results" aria-label="体检结果"><div className="lab-action-line"><p role="status">{result.rows.filter(row=>row.status==="parsed").length} / {result.rows.length} 份解析成功</p><button type="button" className="button" onClick={()=>download("StructuraLab-intake-QC.csv","text/csv;charset=utf-8",qcCsv(result.rows))}>导出体检 CSV</button></div>
      {result.rows.map(row=><details key={row.file.id} className="qc-result" data-status={row.status}><summary>{row.file.name} · v{row.file.version} · {qcLabel[row.status]||row.status}{row.status==="parsed"&&" · "+row.model_count+" 个模型 / "+row.chain_records_total+" 条链记录"}</summary>
        {row.message ? <p>{row.message}</p> : <>
          <p>源声明的缺失行：{row.source_declared_missing_rows ?? "未见声明（不是零缺失）"}。坐标原子记录 {row.atom_record_count}；未扩展为生物学组装体。</p>
          {row.chain_preview_truncated && <p>显示和导出前 200 条链。完整解析请使用单文件结构报告。</p>}
          <div className="table-scroll" role="region" tabIndex={0} aria-label="作者链与标签链"><table><thead><tr><th scope="col">模型</th><th scope="col">作者链</th><th scope="col">标签链</th><th scope="col">原子记录</th></tr></thead><tbody>{row.chains?.map((c,i)=><tr key={c.key+":"+i}><td>{c.model_id}</td><td>{c.auth_asym_id || "空作者编号"}</td><td>{c.label_asym_ids.length ? c.label_asym_ids.join(" / ") : "未提供"}</td><td>{c.atom_count}</td></tr>)}</tbody></table></div>
        </>}
      </details>)}
    </section>}
  </div>;
}

