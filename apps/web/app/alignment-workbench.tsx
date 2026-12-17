"use client";
import dynamic from "next/dynamic";
import { useEffect, useMemo, useState } from "react";
import { ChevronLeft, ChevronRight, FolderOpen, Info, Layers3, LoaderCircle, Play, RefreshCw, Search, ShieldCheck } from "lucide-react";
import { scienceApi, taskLabels, type AlignmentReport, type AlignmentSourceID, type Navigate, type ScientificFile, type StructureReport, type ToolDefinition } from "./science-types";
import { useProjectTasks } from "./use-project-tasks";
import TaskPagination from "./task-pagination";
import TaskDetails, { taskDate, taskInputNames } from "./task-details";

import { ComparisonShelf, SavedComparison } from "./saved-comparison";
const AlignmentViewer = dynamic(() => import("./alignment-viewer"), { ssr: false, loading: () => <div className="panel empty viewer-placeholder"><LoaderCircle className="spin" /><p>加载 Mol* 叠合视图…</p></div> });
type Selection = { fileId: string; modelId: string; chainKey: string; authAsymId: string | null };
const emptySelection = (fileId = ""): Selection => ({ fileId, modelId: "", chainKey: "", authAsymId: null });
const sourceName = (value: AlignmentSourceID) => `${value.auth_asym_id || "∅"}:${value.auth_seq_id}${value.insertion_code} ${value.comp_id}`;
const fixed = (value: number, precision = 4) => Number.isFinite(value) ? value.toFixed(precision) : "—";

function AlignmentInput({ role, files, selection, change }: { role: "mobile" | "reference"; files: ScientificFile[]; selection: Selection; change: (value: Selection) => void }) {
  const [report, setReport] = useState<StructureReport | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const label = role === "mobile" ? "移动" : "参考";
  const file = files.find(item => item.id === selection.fileId);
  const chains = report?.chains.filter(item => item.model_id === selection.modelId && item.polymer_residue_count > 0) || [];
  useEffect(() => {
    setReport(null); setError(""); if (!selection.fileId) return;
    const controller = new AbortController();
    void scienceApi<StructureReport>(`/files/${selection.fileId}/structure`, { signal: controller.signal }).then(value => { if (!controller.signal.aborted) setReport(value); }).catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [selection.fileId, retry]);
  return <section className={`panel alignment-input ${role}`} data-testid={`alignment-${role}-input`}><div className="section-heading"><div><h2><i className={`alignment-swatch ${role}`} />{label}结构 <span>{role === "mobile" ? "Mobile" : "Reference"}</span></h2><p>{role === "mobile" ? "计算刚体变换，叠合到参考结构" : "保持原始坐标，作为叠合参考"}</p></div><span className="mini-badge">{role === "mobile" ? "M" : "R"}</span></div><div className="alignment-input-fields">
    <label>{label}文件<select aria-label={`${label}文件`} value={selection.fileId} onChange={event => change(emptySelection(event.target.value))}><option value="">选择 PDB / mmCIF 文件</option>{files.map(item => <option key={item.id} value={item.id}>{item.name} · v{item.version}</option>)}</select></label>
    <div className="alignment-model-chain"><label>{label}模型<select aria-label={`${label}模型`} value={selection.modelId} disabled={!report} onChange={event => change({ ...selection, modelId: event.target.value, chainKey: "", authAsymId: null })}><option value="">明确选择源模型</option>{report?.models.map(item => <option key={item.model_id} value={item.model_id}>Model {item.model_id} · {item.atom_count} atoms</option>)}</select></label><label>{label}作者链<select aria-label={`${label}作者链`} value={selection.chainKey} disabled={!selection.modelId || !report} onChange={event => { const chain = chains.find(item => item.key === event.target.value); change({ ...selection, chainKey: chain?.key || "", authAsymId: chain?.auth_asym_id ?? null }); }}><option value="">明确选择一条链</option>{chains.map(item => <option key={item.key} value={item.key}>{item.auth_asym_id || "∅（空作者链）"} · {item.polymer_residue_count} polymer residues</option>)}</select></label></div>
    {selection.fileId && !report && !error && <p className="alignment-loading"><LoaderCircle className="spin" size={13} />读取模型与作者链…</p>}
    {error && <div className="inline-error" role="alert">{error}<button className="text-button" onClick={() => setRetry(value => value + 1)}>重新读取{label}结构</button></div>}
    {file && <div className="alignment-file-meta"><span>v{file.version} · {file.format === "cif" ? "mmCIF" : "PDB"} · {file.source_type === "experimental" ? "实验来源声明" : file.source_type === "predicted" ? "计算预测声明" : "来源未声明"}</span><code title="输入 SHA-256">{file.sha256}</code></div>}
  </div></section>;
}

type WorkbenchProps = { files: ScientificFile[]; projectId: string; navigate: Navigate; taskId?: string; initialFileId?: string; sceneId?: string };
export default function AlignmentWorkbench({ sceneId, ...props }: WorkbenchProps) {
  if (sceneId) return <SavedComparison key={props.projectId + ":" + sceneId} projectId={props.projectId} id={sceneId} navigate={props.navigate} />;
  return <LiveComparison {...props} />;
}

function LiveComparison({ files, projectId, navigate, taskId, initialFileId }: WorkbenchProps) {
  const structures = files.filter(file => ["pdb", "cif"].includes(file.format));
  const [mobile, setMobile] = useState<Selection>(() => emptySelection(structures.some(item => item.id === initialFileId) ? initialFileId : ""));
  const [reference, setReference] = useState<Selection>(emptySelection);
  const [tool, setTool] = useState<ToolDefinition | null>(null);
  const [toolLoading, setToolLoading] = useState(true);
  const [toolError, setToolError] = useState("");
  const [toolRetry, setToolRetry] = useState(0);
  const tasks = useProjectTasks(projectId, taskId, "usalign_pairwise");
  const [report, setReport] = useState<AlignmentReport | null>(null);
  const [reportError, setReportError] = useState("");
  const [reportRetry, setReportRetry] = useState(0);
  const [selectedPair, setSelectedPair] = useState<number | null>(null);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const reportResult = tasks.detail?.status === "completed" ? tasks.detail.results.find(item => item.name === "alignment.json") : undefined;
  const overlayResult = tasks.detail?.status === "completed" ? tasks.detail.results.find(item => item.name === "overlay.cif") : undefined;
  useEffect(() => {
    const controller = new AbortController(); setToolLoading(true);
    void scienceApi<ToolDefinition[]>("/tools", { signal: controller.signal }).then(values => { if (!controller.signal.aborted) { setTool(values.find(item => item.tool_id === "usalign_pairwise") || null); setToolError(""); } }).catch(reason => { if (!controller.signal.aborted) setToolError(reason.message); }).finally(() => { if (!controller.signal.aborted) setToolLoading(false); });
    return () => controller.abort();
  }, [toolRetry]);
  useEffect(() => { if (initialFileId && structures.some(item => item.id === initialFileId)) setMobile(previous => previous.fileId === initialFileId ? previous : emptySelection(initialFileId)); }, [initialFileId, files]);
  useEffect(() => {
    setReport(null); setReportError(""); setSelectedPair(null); setPage(0); setQuery("");
    if (!reportResult) return;
    const controller = new AbortController();
    void scienceApi<AlignmentReport>(`/results/${reportResult.id}/raw`, { signal: controller.signal }).then(value => { if (!controller.signal.aborted) setReport(value); }).catch(reason => { if (!controller.signal.aborted) setReportError(reason.message); });
    return () => controller.abort();
  }, [reportResult?.id, reportRetry]);
  const pairs = useMemo(() => report?.pairs.map((pair, index) => ({ pair, index })).filter(({ pair }) => !query || `${sourceName(pair.mobile)} ${sourceName(pair.reference)} ${pair.mobile.label_asym_id}:${pair.mobile.label_seq_id} ${pair.reference.label_asym_id}:${pair.reference.label_seq_id}`.toLowerCase().includes(query.toLowerCase())) || [], [report, query]);
  const pageCount = Math.max(1, Math.ceil(pairs.length / 50));
  const canSubmit = tool?.available === true && mobile.fileId && reference.fileId && mobile.modelId && reference.modelId && mobile.authAsymId !== null && reference.authAsymId !== null && !tasks.busy;
  async function submit() {
    if (!canSubmit) return;
    const value = await tasks.submit({ tool_id: "usalign_pairwise", file_id: mobile.fileId, reference_file_id: reference.fileId, parameters: { mobile_model_id: mobile.modelId, mobile_auth_asym_id: mobile.authAsymId, reference_model_id: reference.modelId, reference_auth_asym_id: reference.authAsymId, atom_selection: "CA", alignment_mode: "rigid", altloc_policy: "highest_occupancy" } });
    if (value) navigate("alignment", { taskId: value.id, fileId: mobile.fileId });
  }
  return <div className="alignment-workspace">
    <ComparisonShelf projectId={projectId} navigate={navigate} />
    <div className="info-strip"><Layers3 size={22} /><div><strong>US-align · 单蛋白链刚体比对</strong><p>双方明确选择一个源模型和作者链；仅使用实际存在的 Cα。原始文件与原始编号保留在报告中。</p></div><span className={`status-pill ${tool?.available ? "available" : ""}`} data-testid="alignment-tool-availability">{toolLoading ? "检查运行环境…" : tool?.available ? "本地工具可用" : "工具暂不可用"}</span></div>
    {(toolError || (!toolLoading && !tool?.available)) && <div className="inline-error" role="alert">{toolError || tool?.unavailable_reason || "本地 US-align 运行文件尚未就绪。已有结果仍可查看。"}<button className="text-button" onClick={() => setToolRetry(value => value + 1)}>重新检查工具</button></div>}
    {!structures.length ? <section className="panel empty"><FolderOpen size={30} /><h3>添加需要比较的结构</h3><p>同一项目中可选择两份 PDB / mmCIF，也可比较同一文件的不同模型或进行自比对。</p><button className="button primary" onClick={() => navigate("files")}>上传结构文件</button></section> : <><div className="alignment-input-grid"><AlignmentInput role="reference" files={structures} selection={reference} change={setReference} /><AlignmentInput role="mobile" files={structures} selection={mobile} change={setMobile} /></div><section className="panel alignment-method"><div><h3>明确的原子选择</h3><p>Cα · 刚体比对 · 最高正占有率替代构象；占有率相同时优先空标记、A，再按字母顺序。</p><small>每条链需至少 3 个非共线 Cα，上限 5,000；不连续 TER / 多 label 链或微异质性歧义会返回明确错误。</small></div><button className="button primary" disabled={!canSubmit} onClick={() => void submit()}>{tasks.busy ? <LoaderCircle className="spin" size={15} /> : <Play size={15} />}运行结构比对</button></section></>}
    {tasks.error && <div className="inline-error" role="alert">{tasks.error}<button className="text-button" onClick={tasks.retry}>重试任务读取</button></div>}
    <section className="panel alignment-history"><div className="section-heading"><div><h2>比对历史 <span className="count-tag">{tasks.total}</span></h2><p>当前项目 · 双输入与结果持久化</p></div><button className="icon-button" aria-label="刷新比对任务" onClick={tasks.retry}><RefreshCw size={16} /></button></div><div className="alignment-history-select"><label>历史比对任务<select aria-label="历史比对任务" value={tasks.selectedId} onChange={event => { tasks.selectTask(event.target.value); navigate("alignment", { taskId: event.target.value }); }}><option value="">{tasks.loading ? "读取历史任务…" : "选择比对任务"}</option>{tasks.historyTasks.map(item => <option key={item.id} value={item.id}>{taskDate(item.created_at)} · {taskLabels[item.status] || item.status} · {taskInputNames(item, files)}</option>)}</select></label>{!tasks.tasks.length && !tasks.loading && <p>尚无比对记录。完成上方选择后创建第一项任务。</p>}</div><TaskPagination tasks={tasks} /></section>
    {reportError && <div className="inline-error" role="alert">{reportError}<button className="text-button" onClick={() => setReportRetry(value => value + 1)}>重新读取比对报告</button></div>}
    {reportResult && !report && !reportError && <div className="panel empty small"><LoaderCircle className="spin" /><p>读取比对结果…</p></div>}
    {report && <><section className="alignment-result-heading"><div><span className="eyebrow teal">ALIGNMENT RESULT</span><h2>结构叠合与残基对应</h2><p>{report.tool.name} · {report.tool.version} · {report.method}</p></div><span className="status-pill available"><ShieldCheck size={12} /> 两份输入均可追溯</span></section>
      <div className="alignment-metrics" data-testid="alignment-metrics"><div><span>TM-score · 参考归一化（L = {report.reference.length}）</span><strong data-testid="tm-score-reference">{fixed(report.metrics.tm_score_reference)}</strong></div><div><span>TM-score · 移动归一化（L = {report.mobile.length}）</span><strong data-testid="tm-score-mobile">{fixed(report.metrics.tm_score_mobile)}</strong></div><div><span>US-align RMSD / Å</span><strong data-testid="alignment-rmsd">{fixed(report.metrics.rmsd_angstrom, 3)}</strong></div><div><span>独立重算 RMSD / Å</span><strong>{fixed(report.metrics.recomputed_rmsd_angstrom, 3)}</strong></div><div><span>对齐残基对</span><strong data-testid="alignment-pair-count">{report.metrics.aligned_length}</strong></div><div><span>对齐序列一致率</span><strong>{fixed(report.metrics.sequence_identity * 100, 1)}<small>%</small></strong></div></div>
      <p className="science-method"><Info size={14} />两个 TM-score 分别按所选参考 / 移动 Cα 长度归一化；RMSD 的工具值与变换后独立重算值可能受拟合子集和舍入影响。指标不自动判定同源性、活性或功能。</p>
      <div className="alignment-overlay-layout"><section className="panel"><div className="section-heading"><div><h2>派生 Cα 叠合视图</h2><p>R：参考原坐标 · M：移动结构变换后坐标</p></div><span className="mini-badge">Cα only</span></div>{overlayResult ? <AlignmentViewer key={overlayResult.id} resultId={overlayResult.id} expectedSha={overlayResult.sha256} expectedAtoms={report.mobile.length + report.reference.length} pair={selectedPair === null ? null : report.pairs[selectedPair]} save={tasks.detail ? { projectId, taskId: tasks.detail.id, pairIndex: selectedPair, onSaved: id => navigate("alignment", { sceneId: id }) } : undefined} /> : <div className="empty"><p>此任务没有叠合坐标文件。</p></div>}<p className="overlay-source-note">此视图仅含所选 Cα，链重命名为 M / R，残基重新编号为 1…N。它不是全原子结构；下方映射表保留源编号。可保存派生 Cα 视图、配对选择和两份输入的来源信息。</p></section><section className="panel alignment-selection"><div className="section-heading"><h2>配对定位</h2></div>{selectedPair !== null ? <div data-testid="alignment-pair-details"><h3>第 {selectedPair + 1} 对 · {fixed(report.pairs[selectedPair].distance_angstrom, 3)} Å</h3>{(["reference", "mobile"] as const).map(role => { const source = report.pairs[selectedPair][role]; return <div className="paired-source" key={role}><strong><i className={`alignment-swatch ${role}`} />{role === "mobile" ? "移动" : "参考"}：{sourceName(source)}</strong><p>Model {source.model_id} · label {source.label_asym_id ?? "—"}:{source.label_seq_id ?? "—"}</p><p>segment {source.segment_index} · altloc {source.selected_altloc || "∅"} · trace index {source.index}</p><code>{source.key}</code></div>; })}<button className="button" onClick={() => setSelectedPair(null)}>清除配对选择</button></div> : <div className="empty small"><Layers3 size={27} /><p>点击映射表中的“定位”，同时选中双方对应的 Cα。</p></div>}<div className="alignment-exclusions"><p>参考：{report.reference.length} 个 Cα，排除 {report.reference.excluded_count} 项</p><p>移动：{report.mobile.length} 个 Cα，排除 {report.mobile.excluded_count} 项</p></div></section></div>
      <section className="panel alignment-pairs"><div className="section-heading"><div><h2>原始残基映射 <span className="count-tag">{report.pairs.length}</span></h2><p>源 auth / label 编号、插入码与派生坐标中的对应关系</p></div><label className="mapping-search"><Search size={14} /><input aria-label="搜索比对残基" placeholder="搜索源编号或残基…" value={query} onChange={event => { setQuery(event.target.value); setPage(0); }} /></label></div><div className="table-scroll"><table><thead><tr><th>配对</th><th>参考源残基</th><th>移动源残基</th><th>距离 / Å</th><th>定位</th></tr></thead><tbody>{pairs.slice(page * 50, (page + 1) * 50).map(({ pair, index }) => <tr key={index} data-selected={selectedPair === index}><td>{index + 1}</td><td><strong>{sourceName(pair.reference)}</strong><small>label {pair.reference.label_asym_id ?? "—"}:{pair.reference.label_seq_id ?? "—"} · alt {pair.reference.selected_altloc || "∅"}</small></td><td><strong>{sourceName(pair.mobile)}</strong><small>label {pair.mobile.label_asym_id ?? "—"}:{pair.mobile.label_seq_id ?? "—"} · alt {pair.mobile.selected_altloc || "∅"}</small></td><td>{fixed(pair.distance_angstrom, 3)}</td><td><button className="text-button" aria-label={`聚焦配对 ${index + 1}`} data-testid="alignment-pair-select" data-pair-index={index} onClick={() => setSelectedPair(index)}>定位</button></td></tr>)}</tbody></table>{!pairs.length && <div className="empty small"><p>没有匹配的残基对。</p></div>}</div><div className="mapping-pagination"><span>{pairs.length} 对 · 每页最多 50 对</span><button className="icon-button" aria-label="映射上一页" disabled={page === 0} onClick={() => setPage(value => value - 1)}><ChevronLeft size={15} /></button><span>{page + 1} / {pageCount}</span><button className="icon-button" aria-label="映射下一页" disabled={page + 1 >= pageCount} onClick={() => setPage(value => value + 1)}><ChevronRight size={15} /></button></div></section>
      <details className="panel alignment-sequences"><summary>查看 US-align 序列对应</summary><pre>{`Mobile     ${report.alignment.mobile}\n           ${report.alignment.markers}\nReference  ${report.alignment.reference}`}</pre></details>
      {!!(report.warnings.length || report.limitations.length) && <section className="panel science-warnings"><h3>方法说明与限制</h3>{[...report.warnings, ...report.limitations].map((warning, index) => <p key={index}>{warning}</p>)}</section>}
    </>}
    {(tasks.selectedId || tasks.detail) && <TaskDetails task={tasks.detail} files={files} selectedId={tasks.selectedId} busy={tasks.busy} cancel={() => void tasks.cancel()} navigate={navigate} alignment />}
  </div>;
}
