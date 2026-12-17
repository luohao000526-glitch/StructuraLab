"use client";

import { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { ArrowDownToLine, ChevronLeft, ChevronRight, LoaderCircle, RefreshCw } from "lucide-react";
import { scienceApi, type Navigate } from "./science-types";
import { parseViewState, sha256, viewArtifactUrl, type SavedView, type ViewSummary } from "./view-state";

const PlateStudio = dynamic(() => import("./plate-studio"), { loading: () => <p role="status">加载图版工作区…</p> });

const date = (value: string) => new Date(value).toLocaleString("zh-CN", { hour12: false });
const archiveLimit = 12 * 1024 * 1024;

function FigureArchive({record}: {record: SavedView}) {
  const request = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  useEffect(() => () => request.current?.abort(), []);

  async function download() {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true); setError(""); setDone(false);
    try {
      const uri = "/api/view-exports/" + encodeURIComponent(record.id) + "/archive?project_id=" + encodeURIComponent(record.project_id);
      const response = await fetch(uri,{signal:controller.signal,cache:"no-store"});
      if (!response.ok) {
        const message: {detail?: unknown} = await response.json().catch(() => ({}));
        throw new Error(typeof message.detail === "string" ? message.detail : "图件打包未完成，请重试。");
      }
      const size = Number(response.headers.get("content-length"));
      const digest = response.headers.get("x-content-sha256") || "";
      const filename = /filename="(StructuraLab-view-[a-f0-9]{12}\.zip)"/.exec(response.headers.get("content-disposition") || "")?.[1];
      if (!filename || response.headers.get("content-type")?.split(";")[0] !== "application/zip" ||
          !/^[a-f0-9]{64}$/.test(digest) || !Number.isSafeInteger(size) || size < 4 || size > archiveLimit) {
        throw new Error("图件包信息无效，未保存文件。");
      }
      const buffer = await response.arrayBuffer();
      if (buffer.byteLength !== size || await sha256(buffer) !== digest) throw new Error("图件包校验不通过，未保存文件。");
      if (controller.signal.aborted) return;
      const url = URL.createObjectURL(new Blob([buffer],{type:"application/zip"}));
      const link = document.createElement("a");
      link.href = url; link.download = filename; link.click();
      setTimeout(() => URL.revokeObjectURL(url),30000);
      setDone(true);
    } catch(reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "图件下载失败。");
    } finally {
      if (request.current === controller) request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return <div className="figure-archive">
    <button type="button" className="button" aria-describedby="figure-archive-note" disabled={busy} onClick={() => void download()}>
      {busy ? <LoaderCircle size={15} className="spin" aria-hidden="true" /> : <ArrowDownToLine size={15} aria-hidden="true" />}
      {busy ? "正在核对文件…" : "下载图件 ZIP"}
    </button>
    <p id="figure-archive-note">含 PNG、视图状态、来源和校验清单。不附带原始坐标文件；分享前请核对图和文件名。</p>
    {error && <p className="inline-error" role="alert">{error}</p>}
    {done && <p role="status">已校验图件包并交给浏览器下载。</p>}
  </div>;
}

function Preview({ id, projectId, title }: {id:string; projectId:string; title:string}) {
  const [failed,setFailed] = useState(false);
  return failed ? <p role="status">预览读取失败，文件可能已变动。请重读记录。</p>
    : <img src={viewArtifactUrl(id,"view.png",projectId,false)} alt={title} onError={() => setFailed(true)} />;
}

type Props = { projectId: string; viewId?: string; plateId?: string; navigate: Navigate };
export default function FiguresWorkbench({ projectId, viewId, plateId, navigate }: Props) {
  if (plateId) return <PlateStudio key={projectId + ":" + plateId} projectId={projectId} plateId={plateId} navigate={navigate} />;
  return <SavedViews projectId={projectId} viewId={viewId} navigate={navigate} />;
}
function SavedViews({projectId,viewId,navigate}: Props) {
  const [items,setItems]=useState<ViewSummary[]>([]);
  const [offset,setOffset]=useState(0);
  const [loading,setLoading]=useState(true);
  const [error,setError]=useState("");
  const [retry,setRetry]=useState(0);
  const [loaded,setLoaded]=useState<{id:string; record:SavedView} | null>(null);
  const [detailError,setDetailError]=useState("");
  const [detailRetry,setDetailRetry]=useState(0);

  useEffect(() => { setItems([]); setOffset(0); setLoaded(null); }, [projectId]);
  useEffect(() => {
    if (!projectId) { setLoading(false); return; }
    const controller = new AbortController();
    setLoading(true); setError("");
    void scienceApi<ViewSummary[]>("/view-exports?project_id="+encodeURIComponent(projectId)+"&offset="+offset+"&limit=100", {signal:controller.signal})
      .then(values => {
        if (controller.signal.aborted) return;
        if (values.some(item => item.project_id !== projectId)) throw new Error("绘图记录项目不一致。");
        setItems(values);
      }).catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "绘图记录读取失败。"); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  },[projectId,offset,retry]);
  useEffect(() => {
    setLoaded(null); setDetailError("");
    if (!projectId || !viewId) return;
    const controller=new AbortController();
    void scienceApi<SavedView>("/view-exports/"+encodeURIComponent(viewId)+"?project_id="+encodeURIComponent(projectId),{signal:controller.signal})
      .then(value => {
        if (controller.signal.aborted) return;
        const state=parseViewState(value.state);
        if (value.project_id !== projectId || state.source.project_id !== projectId || value.id !== viewId) throw new Error("绘图记录不属于当前项目。");
        setLoaded({id:viewId,record:{...value,state}});
      }).catch(reason => { if (!controller.signal.aborted) setDetailError(reason instanceof Error ? reason.message : "绘图详情读取失败。"); });
    return () => controller.abort();
  },[projectId,viewId,detailRetry]);

  const record=loaded?.id === viewId && loaded?.record.project_id === projectId ? loaded.record : null;
  function reopen(value: SavedView) {
    const source=value.state.source;
    navigate(source.kind==="prepared" ? "preparation" : "explorer",{viewId:value.id,fileId:source.file_id,taskId:source.task_id || undefined});
  }
  return <div className="figure-ledger">
    <section className="panel figure-index" aria-label="绘图记录">
      <div className="figure-index-heading"><h2>已保存的视图</h2><button type="button" className="icon-button" aria-label="刷新绘图历史" onClick={() => setRetry(x => x+1)}><RefreshCw size={15} aria-hidden="true" /></button></div>
      <div className="figure-index-heading"><button type="button" className="button" onClick={() => navigate("figures",{plateId:"new"})}>图版编辑与历史</button></div>
      {error ? <div className="inline-error" role="alert">{error}<button type="button" className="text-button" onClick={() => setRetry(x => x+1)}>重新读取</button></div>
        : loading ? <p className="figure-ledger-note" role="status">读取已保存的视图…</p>
        : !items.length ? <div className="figure-ledger-note"><p>此页没有视图。在三维画布生成预览，再选择“保存到项目”。</p><button type="button" className="button" onClick={() => navigate("explorer",{})}>打开三维结构</button></div>
        : <ul className="figure-index-list">{items.map(item => <li key={item.id}><button type="button" data-testid="view-export-row" data-view-id={item.id} aria-pressed={viewId===item.id} onClick={() => navigate("figures",{viewId:item.id})}>
          <strong>{item.title}</strong><span>{item.source_name} · 模型 {item.model_id}</span><small>{item.width} × {item.height} px · {date(item.created_at)}</small>
        </button></li>)}</ul>}
      {(offset>0 || items.length===100) && <div className="figure-index-heading">
        <button type="button" className="icon-button" aria-label="绘图历史上一页" disabled={offset===0||loading} onClick={() => setOffset(n => Math.max(0,n-100))}><ChevronLeft size={16} aria-hidden="true" /></button>
        <span>{items.length ? offset+1 : offset}–{offset+items.length}</span>
        <button type="button" className="icon-button" aria-label="绘图历史下一页" disabled={items.length<100||loading} onClick={() => setOffset(n => n+100)}><ChevronRight size={16} aria-hidden="true" /></button>
      </div>}
    </section>
    {detailError ? <div className="inline-error" role="alert">{detailError}<button type="button" className="text-button" onClick={() => setDetailRetry(n => n+1)}>重新读取绘图详情</button></div>
      : viewId && !record ? <p className="figure-ledger-note" role="status"><LoaderCircle size={15} className="spin" aria-hidden="true" />核对已存文件…</p>
      : !record ? <p className="figure-ledger-note figure-no-selection">选择一条记录可查看图片、恢复视图或下载图件。</p>
      : <section className="panel figure-sheet" data-testid="view-export-detail" data-view-id={record.id}>
        <div className="figure-index-heading"><div><h2>{record.title}</h2><p>{record.state.source.name} · 模型 {record.state.model.id} · {record.state.image.width} × {record.state.image.height} px</p></div>
          <button className="button primary" onClick={() => reopen(record)}>恢复此视图</button></div>
        <div className="figure-sheet-preview"><Preview key={record.id} id={record.id} projectId={projectId} title={record.title} /></div>
        <FigureArchive key={record.id} record={record} />
        <details className="figure-provenance"><summary>来源、显示与校验值</summary>
          <dl><div><dt>源文件</dt><dd>{record.state.source.name} · {record.state.source.kind === "prepared" ? "准备派生" : "原始结构"}</dd></div>
            <div><dt>保存时间</dt><dd>{date(record.created_at)}</dd></div>
            <div><dt>表示与选择</dt><dd>{record.state.display.representation} · {record.state.display.color} · 已选 {record.state.selection.count} 原子</dd></div>
            <div><dt>渲染来源 SHA-256</dt><dd><code>{record.state.source.sha256}</code></dd></div>
            {record.state.source.kind==="prepared" && <div><dt>原始输入 SHA-256</dt><dd><code>{record.state.source.original_sha256}</code></dd></div>}
          </dl><p>来源与文件完整性已校验。PNG 是客户端实际渲染，不用于判断结构质量。</p>
        </details>
        <details className="figure-provenance"><summary>单独下载文件</summary><ul>{record.artifacts.map(item =>
          <li key={item.name}><a href={viewArtifactUrl(record.id,item.name,projectId)} download={item.name}>{item.name}</a> · {item.size.toLocaleString("zh-CN")} B</li>)}</ul>
        </details>
      </section>}
  </div>;
}

