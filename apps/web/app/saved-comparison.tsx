"use client";
import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { ArrowDownToLine, ArrowLeft, LoaderCircle } from "lucide-react";
import { scienceApi, type Navigate } from "./science-types";
import { projectLabPath, recordLabPath, type LabListing, type LabRow } from "./lab-links";
import type { ComparisonAppearance } from "./alignment-viewer";

const SavedViewer = dynamic(() => import("./alignment-viewer"), { ssr: false, loading: () => <p role="status">读取三维渲染器…</p> });
type Binding = { file_id: string; name: string; version: number; format: string; sha256: string; auth_asym_id: string; model_id: string; selected_ca: number };
type PairSource = { index: number; auth_asym_id?: string; label_asym_id?: string | null; auth_seq_id?: string; insertion_code?: string };
type ComparisonRecord = LabRow & {
  descriptor: { format: string; capture: ComparisonAppearance; binding: {
    expected_overlay_atoms: number; analysis_task_id: string; engine: { name: string; version: string; wrapper_version: string };
    sources: { mobile: Binding; reference: Binding };
    stored_artifacts: Record<string, { id: string; sha256: string; size: number }>;
    metrics: Record<string, number>;
    transform: { convention: string; rotation: number[][]; translation: number[] };
    selected_pair: { mobile: PairSource; reference: PairSource; distance_angstrom: number } | null;
    limits: string;
  } };
};

export function ComparisonShelf({ projectId, navigate }: { projectId: string; navigate: Navigate }) {
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const [listing, setListing] = useState<LabListing | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setListing(null); setError("");
    void scienceApi<LabListing>(projectLabPath(projectId) + "/lab-records?kind=comparison&offset=" + offset, { signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) setListing(value); })
      .catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [open, offset, projectId]);
  return <details className="panel lab-fold" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>已保存比较场景</summary>
    <div className="lab-fold-body">
      <p>打开本地保存的 Cα 叠合、输入版本与镜头，无需重新运行 US-align。</p>
      {error ? <p className="inline-error" role="alert">{error}</p> : !listing ? <p role="status">读取场景…</p> : listing.records.length ? <>
        <ul className="lab-record-list">{listing.records.map(row => <li key={row.id}><button className="text-button" type="button" onClick={() => navigate("alignment", { sceneId: row.id })}>{row.title}</button><time dateTime={row.created_at}>{new Date(row.created_at).toLocaleString("zh-CN")}</time></li>)}</ul>
        {(offset > 0 || listing.next_offset !== null) && <div className="lab-actions"><button className="button" disabled={!offset} onClick={() => setOffset(Math.max(0, offset - 60))}>上一页</button><button className="button" disabled={listing.next_offset === null} onClick={() => setOffset(listing.next_offset ?? 0)}>下一页</button></div>}
      </> : <p>没有保存过场景。打开已完成的比对，在叠合图下保存。</p>}
    </div>
  </details>;
}

export function SavedComparison({ id, projectId, navigate }: { id: string; projectId: string; navigate: Navigate }) {
  const [record, setRecord] = useState<ComparisonRecord | null>(null);
  const [error, setError] = useState("");
  const [show3D, setShow3D] = useState(true);
  const [retry, setRetry] = useState(0);
  const path = recordLabPath(projectId, id);
  useEffect(() => {
    const controller = new AbortController(); setError(""); setRecord(null);
    void scienceApi<ComparisonRecord>(path, { signal: controller.signal }).then(value => {
      if (!controller.signal.aborted) {
        if (value.kind !== "comparison" || value.project_id !== projectId || !value.descriptor.binding.stored_artifacts["overlay.cif"]) { setError("链接不是本项目的比较场景。"); return; }
        setRecord(value);
      }
    }).catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [path, projectId, retry]);
  const binding = record?.descriptor.binding;
  return <div className="alignment-workspace">
    <div className="lab-actions"><button className="text-button" onClick={() => navigate("alignment")}><ArrowLeft size={15} />比对工作区</button></div>
    {error ? <p role="alert" className="inline-error">{error} <button type="button" className="text-button" onClick={() => setRetry(n => n + 1)}>重试读取</button></p> : !record || !binding ? <p role="status"><LoaderCircle size={16} className="spin" /> 核验来源和已保存场景…</p> : <>
      <section className="panel lab-record" data-testid="saved-comparison" data-record-id={id}>
        <div className="section-heading"><div><h2>{record.title}</h2><p>保存的派生 Cα 叠合 · 仅本地 · 不触发重新比对</p></div></div>
        <div className="lab-actions">
          <a className="button" href={"/api" + path + "/archive"}><ArrowDownToLine size={15} />下载比较 ZIP</a>
          <button type="button" className="text-button" onClick={() => navigate("alignment", { taskId: binding.analysis_task_id })}>打开原比对结果</button>
          <button type="button" className="text-button" aria-pressed={!show3D} onClick={() => setShow3D(value => !value)}>{show3D ? "查看保存的 PNG" : "恢复三维视图"}</button>
        </div>
        {show3D ? <SavedViewer resultId={binding.stored_artifacts["overlay.cif"].id} expectedSha={binding.stored_artifacts["overlay.cif"].sha256} expectedAtoms={binding.expected_overlay_atoms} initial={record.descriptor.capture} pair={binding.selected_pair} /> : <figure className="lab-image"><img alt="保存时的派生 Cα 叠合图" src={"/api" + path + "/image"} /><figcaption>PNG 对应保存时的镜头与显示设置。</figcaption></figure>}
        {binding.selected_pair && <p data-testid="saved-comparison-pair">保存的配对：参考 {binding.selected_pair.reference.auth_asym_id ?? ""}:{binding.selected_pair.reference.auth_seq_id ?? ""}{binding.selected_pair.reference.insertion_code || ""} · 移动 {binding.selected_pair.mobile.auth_asym_id ?? ""}:{binding.selected_pair.mobile.auth_seq_id ?? ""}{binding.selected_pair.mobile.insertion_code || ""} · {binding.selected_pair.distance_angstrom.toFixed(3)} Å</p>}
        <details className="lab-metadata"><summary>来源、指标和坐标变换</summary>
          <p>{binding.engine.name} {binding.engine.version} · {binding.engine.wrapper_version}</p>
          <dl>{(["reference", "mobile"] as const).map(role => { const entry = binding.sources[role]; return <div key={role}><dt>{role === "reference" ? "参考 R" : "移动 M"}</dt><dd><button className="text-button" type="button" onClick={() => navigate("files", { fileId: entry.file_id })}>{entry.name} · v{entry.version}</button><br />模型 {entry.model_id} · 作者链 {entry.auth_asym_id || "∅"} · {entry.selected_ca} 个 Cα<br /><code>{entry.sha256}</code></dd></div>; })}</dl>
          <p>对齐 {binding.metrics.aligned_length} 对 · RMSD {binding.metrics.rmsd_angstrom.toFixed(3)} Å · 复算 {binding.metrics.recomputed_rmsd_angstrom.toFixed(3)} Å · TM-score（参考 / 移动）{binding.metrics.tm_score_reference.toFixed(3)} / {binding.metrics.tm_score_mobile.toFixed(3)}</p>
          <p><code>{binding.transform.convention}</code></p>
          <pre aria-label="实际保存的坐标变换">{JSON.stringify({ rotation: binding.transform.rotation, translation: binding.transform.translation }, null, 2)}</pre>
          <p>{binding.limits}</p>
        </details>
      </section>
    </>}
  </div>;
}

