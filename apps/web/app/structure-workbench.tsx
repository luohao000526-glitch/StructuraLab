"use client";

import dynamic from "next/dynamic";
import { useEffect, useMemo, useRef, useState } from "react";
import { Atom, ArrowRight, FileDown, FolderOpen, Info, LoaderCircle, Search, ShieldCheck } from "lucide-react";
import { scienceApi, residueIdentity, type ScientificFile, type StructureReport, type Residue, type TaskRecord, type Navigate } from "./science-types";

import { useViewControls } from "./use-view-controls";
import type { SavedView, ViewSource } from "./view-state";
import { QuickstartGuide } from "./quickstart-guide";
import DistanceWorkbench from "./distance-workbench";

const MolstarViewer = dynamic(() => import("./molstar-viewer"), { ssr: false, loading: () => <div className="empty viewer-placeholder"><LoaderCircle className="spin" /><p>正在加载 Mol* 渲染引擎…</p></div> });
const kinds: Record<string, string> = { all: "全部", polymer: "聚合物", ligand: "配体", metal: "金属", water: "水" };
const sourceLabels: Record<string, string> = { unknown: "未知 / 未声明", experimental: "实验结构", predicted: "计算预测" };
type Props = { files: ScientificFile[]; mode: "explorer" | "visualization" | "preparation"; navigate: Navigate; initialFileId?: string; projectId: string; savedView?: SavedView; taskId?: string; onImport?: () => void; onUpload?: () => void };

export default function StructureWorkbench({ files, mode, navigate, initialFileId, projectId, savedView, taskId, onImport, onUpload }: Props) {
  const structures = useMemo(() => files.filter(file => file.format === "pdb" || file.format === "cif"), [files]);
  const [fileId, setFileId] = useState(structures.some(item => item.id === initialFileId) ? initialFileId! : structures[0]?.id || "");
  const [parsed, setParsed] = useState<{fileId: string; report: StructureReport} | null>(null);
  const report = parsed?.fileId === fileId ? parsed.report : null;
  const [modelId, setModelId] = useState("");
  const [chainKey, setChainKey] = useState("");
  const [residueKey, setResidueKey] = useState("");
  const [selectedCount, setSelectedCount] = useState(0);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [filter, setFilter] = useState("polymer");
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(false);
  const [retry, setRetry] = useState(0);
  const submitGeneration = useRef(0);
  const activeFile = useRef(fileId); activeFile.current = fileId;
  const file = structures.find(item => item.id === fileId);
  const model = report?.models.find(item => item.model_id === modelId);
  const chains = useMemo(() => report?.chains.filter(item => item.model_id === modelId) || [], [report, modelId]);
  const chain = chains.find(item => item.key === chainKey) || null;
  const residues = useMemo(() => report?.residues.filter(item => item.model_id === modelId && (!chain || item.auth_asym_id === chain.auth_asym_id)) || [], [report, modelId, chain]);
  const residue = residues.find(item => item.key === residueKey) || null;
  const viewSource = useMemo<ViewSource | null>(() => file && report?.input_sha256 === file.sha256 ? { kind: "original", project_id: projectId, file_id: file.id, result_id: null, task_id: null, sha256: file.sha256, original_sha256: file.sha256, format: file.format as "pdb" | "cif", name: file.name } : null, [file, report?.input_sha256, projectId]);
  const controls = useViewControls(viewSource, report, setModelId, setChainKey, setResidueKey, savedView);
  const visibleResidues = useMemo(() => residues.filter(item => (filter === "all" || item.kind === filter) && (!search || `${residueIdentity(item)} ${item.label_asym_id ?? ""}:${item.label_seq_id ?? ""}`.toLowerCase().includes(search.trim().toLowerCase()))), [residues, filter, search]);

  useEffect(() => { if (!structures.some(item => item.id === fileId)) setFileId(structures[0]?.id || ""); }, [files, fileId]);
  useEffect(() => { if (initialFileId && structures.some(item => item.id === initialFileId)) setFileId(initialFileId); }, [initialFileId, files]);
  useEffect(() => { submitGeneration.current++; setBusy(false); return () => { submitGeneration.current++; }; }, [fileId]);
  useEffect(() => {
    setParsed(null); setError(""); setSelectedCount(0); setChainKey(""); setResidueKey(""); setModelId("");
    if (!fileId) return;
    const controller = new AbortController(); setLoading(true);
    void scienceApi<StructureReport>(`/files/${fileId}/structure`, { signal: controller.signal }).then(value => { if (!controller.signal.aborted) { setParsed({fileId,report:value}); setModelId(value.models[0]?.model_id || ""); } }).catch(reason => { if (!controller.signal.aborted) setError(reason.message); }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [fileId, retry]);

  function chooseResidue(item: Residue) {
    if (controls.locked) return; controls.selectionChanged();
    const owner = report?.chains.find(candidate => candidate.model_id === item.model_id && candidate.auth_asym_id === item.auth_asym_id);
    setChainKey(owner?.key || ""); setResidueKey(item.key);
  }
  async function submit(toolId: string) {
    if (!fileId || busy) return; setBusy(true); setError("");
    const token = submitGeneration.current;
    const current = () => token === submitGeneration.current && activeFile.current === fileId;
    try { const task = await scienceApi<TaskRecord>("/tasks", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tool_id: toolId, file_id: fileId, parameters: {} }) }); if (current()) navigate("workflow", { taskId: task.id, fileId }); }
    catch (reason) { if (current()) setError(reason instanceof Error ? reason.message : "任务提交失败"); }
    finally { if (current()) setBusy(false); }
  }

  const sequence = files.find(item => item.format === "fasta");
  const firstResidue = visibleResidues[0];
  const residueSelect = useRef<HTMLSelectElement>(null);
  const canvasTools = useRef<HTMLElement>(null);
  const details = useRef<HTMLDetailsElement>(null);
  const distanceRef = useRef<HTMLElement>(null);
  const [openDistance, setOpenDistance] = useState(0);
  const [residueCursor, setResidueCursor] = useState({filterKey:"",page:0});
  const residuePageSize = 150;
  const filterKey = JSON.stringify([fileId,modelId,chainKey,filter,search.trim().toLowerCase()]);
  const residuePages = Math.max(1,Math.ceil(visibleResidues.length / residuePageSize));
  const residuePage = residueCursor.filterKey === filterKey ? Math.min(residuePages - 1, residueCursor.page) : 0;
  const residueOffset = residuePage * residuePageSize;
  const displayedResidues = useMemo(() => visibleResidues.slice(residueOffset, residueOffset + residuePageSize), [visibleResidues, residueOffset]);
  const selectableResidues = useMemo(() => residue && !displayedResidues.some(item => item.key === residue.key)
    ? [residue, ...displayedResidues] : displayedResidues, [residue, displayedResidues]);
  const table = useRef<HTMLDivElement>(null);
  function changePage(next: number) {
    setResidueCursor({filterKey,page:next});
    if (table.current) table.current.scrollTop = 0;
  }
  function focusRegion(node: HTMLElement | null) {
    if (!node) return;
    node.focus({preventScroll:true});
    node.scrollIntoView({block:"start", behavior:"instant"});
  }
  const canShow = Boolean(report && file && model && viewSource);
  if (!structures.length) return <section className="panel empty"><div className="empty-icon"><Atom size={29} /></div><h3>先添加一个结构文件</h3><p>选择本地 PDB 或 mmCIF，解析原始编号并查看三维结构。</p><button className="button primary" onClick={onUpload ?? (() => navigate("files"))}><FolderOpen size={16} />上传结构文件</button>{sequence && <button className="button" onClick={() => navigate("sequence", { fileId: sequence.id })}>查看项目中的 FASTA 序列</button>}{onImport && <button className="button" onClick={onImport}>从 PDB 导入</button>}</section>;

  return <div className={mode === "preparation" ? "science-workspace" : "science-workspace canvas-first"}>
    <section className="viewer-dock panel" aria-label="当前结构与操作" data-testid="viewer-dock">
      <label>结构文件<select aria-label="结构文件" disabled={controls.locked} value={fileId} onChange={event => { setFileId(event.target.value); navigate(mode, { fileId: event.target.value }); }}>{structures.map(item => <option key={item.id} value={item.id}>{item.name} · v{item.version}</option>)}</select></label>
      <div className="viewer-jumps" role="group" aria-label="快捷操作">
        {canShow && mode !== "preparation" && <>
          <button type="button" className="button viewer-jump" onClick={() => focusRegion(canvasTools.current)}><Atom aria-hidden="true" size={15} />三维画布</button>
          {!savedView && <button type="button" className="button viewer-jump" onClick={() => {setOpenDistance(n => n+1);focusRegion(distanceRef.current);}}>测量距离</button>}
          <button type="button" className="button viewer-jump" onClick={() => {
            const area = canvasTools.current?.querySelector<HTMLElement>("[data-testid=view-export-panel] h2");
            focusRegion(area ?? canvasTools.current);
          }}><FileDown aria-hidden="true" size={15} />出图与保存</button>
        </>}
      </div>
    </section>
    {error && <div className="inline-error" role="alert">{error}<button className="text-button" onClick={() => setRetry(value => value + 1)}>重新读取</button></div>}
    {!error && (loading || !report) && <div className="panel empty" role="status"><LoaderCircle className="spin" aria-hidden="true" /><p>读取结构并核对源文件…</p></div>}
    {controls.restoreError && <div className="inline-error" role="alert">{controls.restoreError}</div>}
    {report && file && model && viewSource && <>
      {mode !== "preparation" && <section className="panel structure-viewer-panel" data-testid="structure-view-region" aria-label="交互式分子视图" ref={canvasTools} tabIndex={-1}><MolstarViewer source={viewSource} modelInfo={{ id: model.model_id, index: model.index, atom_count: model.atom_count }} chain={chain?.auth_asym_id ?? null} chainLabels={chain?.label_asym_ids} chainKey={chain?.key || null} residue={residue} onSelection={setSelectedCount} display={controls.display} onDisplayChange={controls.setDisplay} restoreRequest={controls.restoreRequest} onRestore={controls.restore} onLockChange={controls.setLocked} selectionRevision={controls.selectionRevision} navigate={navigate} /><div className="selection-readout" data-testid="selection-summary"><div><strong>{residue ? residueIdentity(residue) : chain ? `作者链 ${chain.auth_asym_id || "∅"}` : "未选择链或残基"}</strong>{residue && <small>auth {residue.auth_asym_id || "∅"}:{residue.auth_seq_id} · insertion {residue.insertion_code || "∅"} · label {residue.label_asym_id ?? "—"}:{residue.label_seq_id ?? "—"}</small>}</div><span>Mol* 已选 <strong data-testid="selected-atom-count">{selectedCount}</strong> 原子</span></div>{residue && selectedCount === 0 && <p className="selection-notice">选择将应用于当前模型；零匹配时请核对作者编号、label 编号与插入码。</p>}</section>}
      {!savedView && mode !== "preparation" && <section ref={distanceRef} className="distance-region" tabIndex={-1} aria-label="基于源坐标的两原子测距">
        <DistanceWorkbench key={projectId + ":" + file.id} projectId={projectId} file={file} files={files} taskId={taskId} navigate={navigate} locked={controls.locked} openSignal={openDistance} />
      </section>}
      <details className="panel structure-settings" data-testid="structure-settings" ref={details}>
        <summary>模型、选择与报告</summary>
        <div className="structure-settings-body">
          <div className="science-controls"><label>模型<select aria-label="结构模型" value={modelId} onChange={event => { setModelId(event.target.value); setChainKey(""); setResidueKey(""); }} disabled={!report || controls.locked}>{report?.models.map(item => <option key={item.model_id} value={item.model_id}>Model {item.model_id} · {item.atom_count} atoms</option>)}</select></label><div className="science-actions">{onImport && <button className="button" disabled={controls.locked} onClick={onImport}>从 PDB 导入</button>}<button className="button" disabled={!report || busy || controls.locked} onClick={() => void submit("structure_summary")}><FileDown size={15} />保存结构报告</button><button className="button" disabled={!report || busy || controls.locked} onClick={() => void submit("residue_mapping")}><FileDown size={15} />导出编号映射</button></div></div>
      <div className="selection-controls panel"><label>作者链<select aria-label="作者链" disabled={controls.locked} value={chainKey} onChange={event => { controls.selectionChanged(); setChainKey(event.target.value); setResidueKey(""); }}><option value="">全部链</option>{chains.map(item => <option key={item.key} value={item.key}>{item.auth_asym_id || "∅（空链）"} · {item.polymer_residue_count} polymer residues</option>)}</select></label><label className="residue-control">残基 / 配体<select ref={residueSelect} aria-label="残基选择" disabled={controls.locked} value={residueKey} onChange={event => { const chosen = residues.find(item => item.key === event.target.value); if (chosen) chooseResidue(chosen); else { controls.selectionChanged(); setResidueKey(""); } }}><option value="">选择当前页的残基编号</option>{selectableResidues.map(item => <option key={item.key} value={item.key}>{residueIdentity(item)} · label {item.label_asym_id ?? "—"}:{item.label_seq_id ?? "—"} · {kinds[item.kind]}</option>)}</select></label><button className="button" disabled={controls.locked} onClick={() => { controls.selectionChanged(); setChainKey(""); setResidueKey(""); }}>清除选择</button></div>
        </div>
      </details>
    {mode !== "preparation" && !savedView && <QuickstartGuide title="使用指南 · 定位链与残基">
      <p>选择模型和作者链，在“残基 / 配体”中选择编号。下面的定位按钮会选中当前链、类型与搜索条件下的第一条记录，三维视图下方会显示选中的原子数。</p>
      <button className="button" disabled={!firstResidue || !viewSource || controls.locked} onClick={() => {
        if (!firstResidue) return;
        chooseResidue(firstResidue);
        if (details.current) details.current.open = true;
        residueSelect.current?.focus();
      }}>定位当前范围的首个残基</button>
    </QuickstartGuide>}

      <details className="panel structure-about">
        <summary>结构摘要、来源与限制</summary>
        <div className="structure-settings-body">
      <section className="structure-title"><div><div className="eyebrow teal">{report.metadata.entry_id || "LOCAL STRUCTURE"}</div><h2>{report.metadata.title || file.name}</h2><p>{report.metadata.experimental_method || "未提供实验方法"}{report.metadata.resolution ? ` · ${report.metadata.resolution} Å` : ""}<span> · </span>来源标注：{sourceLabels[report.metadata.structure_type] || report.metadata.structure_type}</p></div><span className="status-pill available"><ShieldCheck size={11} /> 输入 SHA-256 已验证</span></section>
      <div className="science-stats" data-testid="structure-summary">{[["作者链", model.chain_count], ["聚合物残基", model.polymer_residue_count], ["坐标原子记录", model.atom_count], ["配体", model.ligand_count], ["金属", model.metal_count], ["水", model.water_count]].map(([label, value]) => <div key={label}><span>{label}</span><strong>{value}</strong></div>)}</div>
      <p className="science-method"><Info size={13} />当前模型 {model.model_id}，原子数包含替代构象记录；不扩增生物学组装体。全部 {report.summary.model_count} 个模型合计 {report.summary.atom_count} 个原子记录、{report.summary.residue_count} 个残基。</p>
<aside className="panel structure-inspector"><div className="section-heading"><h2>结构信息</h2><Atom size={17} /></div><dl className="metadata"><div><dt>源文件</dt><dd>{file.name}</dd></div><div><dt>来源元信息</dt><dd>{sourceLabels[report.metadata.structure_type] || "未知"}</dd></div><div><dt>用户声明</dt><dd>{sourceLabels[report.source_type] || "未声明"}</dd></div><div><dt>替代位置原子</dt><dd>{model.altloc_atom_count}</dd></div><div><dt>缺失残基注释</dt><dd>{report.missing_residues.length}</dd></div></dl><p className="inspector-note">{report.metadata.classification_basis}</p><div className="inspector-ligands"><h3>配体与金属 · 当前模型</h3>{[...report.ligands, ...report.metals].filter(item => item.model_id === modelId).length ? [...report.ligands, ...report.metals].filter(item => item.model_id === modelId).map(item => <button key={item.key} className="ligand-chip" onClick={() => chooseResidue(item)}>{residueIdentity(item)}<span>{kinds[item.kind]}</span></button>) : <p>未识别到配体或金属。</p>}</div><div className="inspector-note">配体与金属为坐标组分分类，不证明结合、活性或配位。</div><details className="provenance-details"><summary>查看输入溯源</summary><p>Parser {report.parser_version}</p><code>{report.input_sha256}</code></details></aside>
        </div>
      </details>
      <section className="panel residue-panel"><div className="section-heading"><div><h2>{mode === "preparation" ? "Residue Mapper · 原始编号映射" : "链与残基记录"}</h2><p>保留 auth / label 编号及 insertion code；观察到的序列不等同于完整生物学序列。</p></div><span className="mini-badge">{visibleResidues.length} 条记录</span></div><div className="residue-filters"><div className="format-filters">{Object.entries(kinds).map(([value, label]) => <button key={value} aria-pressed={filter === value} className={filter === value ? "selected" : ""} onClick={() => setFilter(value)}>{label}</button>)}</div><label><Search size={14} /><input aria-label="搜索残基编号" value={search} onChange={event => setSearch(event.target.value)} placeholder="搜索编号 / 组分…" /></label></div><div className="table-scroll residue-table" data-testid="residue-scroll" ref={table} role="region" tabIndex={0} aria-label="残基记录，可独立滚动"><table><thead><tr><th scope="col">作者链</th><th scope="col">作者编号</th><th scope="col">插入码</th><th scope="col">label 链 / 编号</th><th scope="col">组分</th><th scope="col">类型</th><th scope="col">原子</th><th scope="col">Altloc</th><th scope="col">选择</th></tr></thead><tbody>{displayedResidues.map(item => <tr key={item.key} data-selected={residueKey === item.key}><td>{item.auth_asym_id || "∅"}</td><td>{item.auth_seq_id}</td><td>{item.insertion_code || "∅"}</td><td>{item.label_asym_id ?? "—"} / {item.label_seq_id ?? "—"}</td><td><strong>{item.comp_id}</strong></td><td>{kinds[item.kind]}</td><td>{item.atom_count}</td><td>{item.altlocs.join(", ") || "—"}</td><td><button className="icon-button" title={`选择 ${residueIdentity(item)}`} aria-label={`选择 ${residueIdentity(item)}`} onClick={() => chooseResidue(item)}><ArrowRight size={14} /></button></td></tr>)}</tbody></table></div>{residuePages > 1 && <div className="residue-pager"><button type="button" className="button" disabled={residuePage === 0} onClick={() => changePage(residuePage - 1)}>上一页残基</button><span aria-live="polite">{residueOffset+1}–{Math.min(residueOffset+residuePageSize,visibleResidues.length)} / {visibleResidues.length}</span><button type="button" className="button" disabled={residuePage + 1 >= residuePages} onClick={() => changePage(residuePage + 1)}>下一页残基</button></div>}{visibleResidues.length === 0 && <p className="empty">当前筛选下没有残基记录。</p>}</section>
      {chain && <section className="panel sequence-preview"><div className="section-heading"><h2>作者链 {chain.auth_asym_id || "∅"} · 已观察聚合物序列</h2><span className="mini-badge">{chain.polymer_residue_count} residues</span></div><pre>{chain.sequence || "该链没有可转换为序列的聚合物残基。"}</pre><p className="preview-note">不使用序列下标代替 PDB/mmCIF 编号。缺失位点未填补；非标准组分转换以解析报告说明为准。</p></section>}
      {mode === "preparation" && <div className="info-strip"><Info size={18} /><div><strong>当前可用：残基编号映射与注释查看</strong><p>结构清理、链提取、缺失位点修复和格式转换尚未接入。本次操作保留原始文件。</p></div></div>}
      {report.warnings.length > 0 && <section className="panel science-warnings"><h3>解析提示与适用范围</h3>{report.warnings.map((warning, index) => <p key={index}>{warning}</p>)}</section>}
      {report.missing_residues.length > 0 && <details className="panel missing-annotations"><summary>源文件显式缺失残基注释（{report.missing_residues.length}）</summary><pre>{JSON.stringify(report.missing_residues, null, 2)}</pre></details>}
    </>}
  </div>;
}
