"use client";
import dynamic from "next/dynamic";
import { useEffect, useMemo, useState } from "react";
import { Info, LoaderCircle, Search } from "lucide-react";
import { residueIdentity, scienceApi, type Navigate, type TaskResult } from "./science-types";
import type { PreparedStructureReport } from "./preparation-types";

import { useViewControls } from "./use-view-controls";
import type { SavedView, ViewSource } from "./view-state";

const MolstarViewer = dynamic(() => import("./molstar-viewer"), { ssr: false, loading: () => <div className="empty viewer-placeholder"><LoaderCircle className="spin" /><p>加载派生结构渲染引擎…</p></div> });

export default function PreparedStructureView({ result, projectId, taskId, navigate, savedView }: { result: TaskResult; projectId: string; taskId: string; navigate: Navigate; savedView?: SavedView }) {
  const [report, setReport] = useState<PreparedStructureReport | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [modelId, setModelId] = useState("");
  const [chainKey, setChainKey] = useState("");
  const [residueKey, setResidueKey] = useState("");
  const [query, setQuery] = useState("");
  const [selectedCount, setSelectedCount] = useState(0);
  useEffect(() => {
    setReport(null); setError(""); setModelId(""); setChainKey(""); setResidueKey(""); setQuery(""); setSelectedCount(0);
    const controller = new AbortController();
    void scienceApi<PreparedStructureReport>(`/results/${result.id}/structure`, { signal: controller.signal }).then(value => {
      if (controller.signal.aborted) return;
      if (value.result_id !== result.id || value.task_id !== taskId || value.project_id !== projectId || value.source_type !== "derived" || value.input_sha256 !== result.sha256) throw new Error("派生结构身份或 SHA-256 与当前任务不一致，已停止显示。");
      setReport(value); setModelId(value.models[0]?.model_id || "");
    }).catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "派生结构解析失败"); });
    return () => controller.abort();
  }, [result.id, result.sha256, projectId, taskId, retry]);
  const viewSource = useMemo<ViewSource | null>(() => report ? { kind: "prepared", project_id: projectId, file_id: report.original_file_id, result_id: result.id, task_id: taskId, sha256: result.sha256, original_sha256: report.original_input_sha256, format: "cif", name: result.name } : null, [report, result.id, result.sha256, result.name, taskId, projectId]);
  const controls = useViewControls(viewSource, report, setModelId, setChainKey, setResidueKey, savedView, true);
  const model = report?.models.find(item => item.model_id === modelId);
  const chains = report?.chains.filter(item => item.model_id === modelId) || [];
  const chain = chains.find(item => item.key === chainKey) || null;
  const residues = useMemo(() => report?.residues.filter(item => item.model_id === modelId && (!chain || item.auth_asym_id === chain.auth_asym_id)) || [], [report, modelId, chain]);
  const visibleResidues = useMemo(() => residues.filter(item => !query || `${residueIdentity(item)} ${item.label_asym_id ?? ""}:${item.label_seq_id ?? ""}`.toLowerCase().includes(query.toLowerCase())), [residues, query]);
  const residue = residues.find(item => item.key === residueKey) || null;
  return <section className="panel preparation-derived" data-testid="preparation-derived-view" data-result-id={result.id}><div className="section-heading"><div><h2>派生结构 · prepared.cif</h2><p>仅显示本任务生成并校验的坐标；源文件保留在项目中</p></div><span className="status-pill">DERIVED</span></div>
    {error && <div className="inline-error" role="alert"><span>{error}</span><button className="text-button" onClick={() => setRetry(value => value + 1)}>重新读取派生结构</button></div>}
    {!report && !error && <div className="empty small"><LoaderCircle className="spin" /><p>解析已核验的派生 mmCIF…</p></div>}
    {controls.restoreError && <div className="inline-error" role="alert">{controls.restoreError}</div>}
    {report && model && viewSource && <><div className="preparation-view-controls"><label>派生模型<select aria-label="派生结构模型" disabled={controls.locked} value={modelId} onChange={event => { setModelId(event.target.value); setChainKey(""); setResidueKey(""); setSelectedCount(0); }}>{report.models.map(item => <option key={item.model_id} value={item.model_id}>Model {item.model_id} · {item.atom_count} atoms</option>)}</select></label><label>派生作者链<select aria-label="派生作者链" disabled={controls.locked} value={chainKey} onChange={event => { controls.selectionChanged(); setChainKey(event.target.value); setResidueKey(""); }}><option value="">全部作者链</option>{chains.map(item => <option key={item.key} value={item.key}>auth {item.auth_asym_id || "∅"} · label {item.label_asym_ids.join(", ") || "∅"} · {item.atom_count} atoms</option>)}</select></label><label>派生残基 / 配体<select aria-label="派生残基选择" disabled={controls.locked} value={residueKey} onChange={event => { controls.selectionChanged(); const chosen = residues.find(item => item.key === event.target.value); setResidueKey(chosen?.key || ""); if (chosen) setChainKey(chains.find(item => item.auth_asym_id === chosen.auth_asym_id)?.key || ""); }}><option value="">选择残基或配体</option>{visibleResidues.slice(0, 500).map(item => <option key={item.key} value={item.key}>{residueIdentity(item)} · label {item.label_asym_id ?? "∅"}:{item.label_seq_id ?? "∅"}</option>)}</select></label><label className="preparation-residue-search"><Search size={13} /><input aria-label="搜索派生残基" disabled={controls.locked} placeholder="搜索原始编号 / 组分" value={query} onChange={event => { controls.selectionChanged(); setQuery(event.target.value); setResidueKey(""); }} /></label></div>
      {visibleResidues.length > 500 && <p className="preview-note">下拉仅显示前 500 项；搜索编号可定位其他残基。</p>}
      <p className="science-method"><Info size={13} />当前源模型 ID {model.model_id}：{model.atom_count} 个原子记录、{model.residue_count} 个残基；派生文件全部模型合计 {report.summary.atom_count} 个原子。作者链选择可能覆盖多个 label 链，残基选择使用完整源身份与坐标。</p>
      <MolstarViewer key={result.id} source={viewSource} modelInfo={{ id: model.model_id, index: model.index, atom_count: model.atom_count }} chain={chain?.auth_asym_id ?? null} chainLabels={chain?.label_asym_ids} chainKey={chain?.key || null} residue={residue} onSelection={setSelectedCount} display={controls.display} onDisplayChange={controls.setDisplay} restoreRequest={controls.restoreRequest} onRestore={controls.restore} onLockChange={controls.setLocked} selectionRevision={controls.selectionRevision} navigate={navigate} />
      <div className="selection-readout" data-testid="selection-summary"><div><strong>{residue ? residueIdentity(residue) : chain ? `作者链 ${chain.auth_asym_id || "∅"}` : "未选择链或残基"}</strong>{residue && <small>auth {residue.auth_asym_id || "∅"}:{residue.auth_seq_id} · insertion {residue.insertion_code || "∅"} · label {residue.label_asym_id ?? "∅"}:{residue.label_seq_id ?? "∅"}</small>}</div><span>Mol* 已选 <strong data-testid="selected-atom-count">{selectedCount}</strong> 原子</span><button className="text-button" disabled={controls.locked} onClick={() => { controls.selectionChanged(); setChainKey(""); setResidueKey(""); }}>清除派生选择</button></div>
      <p className="preparation-view-note">视图默认显示保留的结构水。替代标签按筛选结果保留；本过程没有新增坐标、修复缺失位点或生成生物学组装体。</p>
      <details className="provenance-details"><summary>派生坐标与原始输入的校验值</summary><p>prepared.cif SHA-256</p><code data-testid="prepared-structure-sha">{report.input_sha256}</code><p>原始输入 SHA-256</p><code>{report.original_input_sha256}</code></details>
      {!!report.warnings.length && <div className="science-warnings"><h3>派生坐标解析提示</h3>{report.warnings.map((warning, index) => <p key={index}>{warning}</p>)}</div>}
    </>}
  </section>;
}
