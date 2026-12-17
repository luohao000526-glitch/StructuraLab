"use client";
import { useEffect, useState } from "react";
import { ArrowDownToLine, FolderOpen, Info, LoaderCircle, Play, RefreshCw, ShieldCheck, SlidersHorizontal } from "lucide-react";
import { scienceApi, taskLabels, type Navigate, type ScientificFile, type ToolDefinition } from "./science-types";
import { defaultPreparationParameters, type PreparationOptions, type PreparationParameters, type PreparationReport } from "./preparation-types";
import { useProjectTasks } from "./use-project-tasks";
import TaskPagination from "./task-pagination";
import TaskDetails, { taskDate, taskInputNames } from "./task-details";
import PreparationForm from "./preparation-form";
import PreparationReportView from "./preparation-report-view";
import PreparedStructureView from "./prepared-structure-view";
import type { SavedView } from "./view-state";

export default function PreparationWorkbench({ files, projectId, navigate, taskId, initialFileId, savedView }: { files: ScientificFile[]; projectId: string; navigate: Navigate; taskId?: string; initialFileId?: string; savedView?: SavedView }) {
  const structures = files.filter(item => ["pdb", "cif"].includes(item.format));
  const [fileId, setFileId] = useState(structures.some(item => item.id === initialFileId) ? initialFileId! : structures[0]?.id || "");
  const [options, setOptions] = useState<PreparationOptions | null>(null);
  const [optionsError, setOptionsError] = useState("");
  const [optionsRetry, setOptionsRetry] = useState(0);
  const [parameters, setParameters] = useState<PreparationParameters>(defaultPreparationParameters);
  const [tool, setTool] = useState<ToolDefinition | null>(null);
  const [toolLoading, setToolLoading] = useState(true);
  const [toolError, setToolError] = useState("");
  const [toolRetry, setToolRetry] = useState(0);
  const tasks = useProjectTasks(projectId, taskId, "structure_prepare");
  const [loadedReport, setLoadedReport] = useState<{ resultId: string; value: PreparationReport } | null>(null);
  const [reportError, setReportError] = useState("");
  const [reportRetry, setReportRetry] = useState(0);
  const file = structures.find(item => item.id === fileId);
  const currentOptions = options?.input.sha256 === file?.sha256 && options?.file_id === fileId ? options : null;
  const reportResult = tasks.detail?.status === "completed" ? tasks.detail.results.find(item => item.name === "preparation.json") : undefined;
  const report = loadedReport?.resultId === reportResult?.id ? loadedReport?.value : null;
  const structureResult = tasks.detail?.status === "completed" ? tasks.detail.results.find(item => item.name === "prepared.cif") : undefined;
  const mappingResult = tasks.detail?.results.find(item => item.name === "atom_changes.csv");
  const inputSha = tasks.detail?.input_sha256;
  useEffect(() => { if (!structures.some(item => item.id === fileId)) setFileId(structures[0]?.id || ""); }, [files, fileId]);
  useEffect(() => { if (initialFileId && structures.some(item => item.id === initialFileId)) setFileId(initialFileId); }, [initialFileId, files]);
  useEffect(() => { setParameters(defaultPreparationParameters()); }, [fileId]);
  useEffect(() => {
    setOptions(null); setOptionsError(""); if (!fileId) return;
    const controller = new AbortController();
    void scienceApi<PreparationOptions>(`/files/${fileId}/preparation-options`, { signal: controller.signal }).then(value => {
      if (controller.signal.aborted) return;
      if (value.file_id !== fileId || value.input.sha256 !== file?.sha256 || value.schema_version !== "1") throw new Error("准备选项与当前源文件身份或 SHA-256 不一致，请重新读取。");
      setOptions(value);
    }).catch(reason => { if (!controller.signal.aborted) setOptionsError(reason instanceof Error ? reason.message : "准备选项读取失败"); });
    return () => controller.abort();
  }, [fileId, file?.sha256, optionsRetry]);
  useEffect(() => {
    const controller = new AbortController(); setToolLoading(true);
    void scienceApi<ToolDefinition[]>("/tools", { signal: controller.signal }).then(values => { if (!controller.signal.aborted) { setTool(values.find(item => item.tool_id === "structure_prepare") || null); setToolError(""); } }).catch(reason => { if (!controller.signal.aborted) setToolError(reason.message); }).finally(() => { if (!controller.signal.aborted) setToolLoading(false); });
    return () => controller.abort();
  }, [toolRetry]);
  useEffect(() => {
    setLoadedReport(null); setReportError(""); if (!reportResult) return;
    const controller = new AbortController();
    void scienceApi<PreparationReport>(`/results/${reportResult.id}/raw`, { signal: controller.signal }).then(value => {
      if (controller.signal.aborted) return;
      if (value.schema_version !== "1" || value.input.sha256 !== inputSha || value.atoms.length !== value.metrics.input_atoms || value.metrics.output_atoms + value.metrics.removed_atoms !== value.metrics.input_atoms) throw new Error("准备报告的输入校验值或修改记录数量不一致，已停止显示。");
      setLoadedReport({ resultId: reportResult.id, value });
    }).catch(reason => { if (!controller.signal.aborted) setReportError(reason instanceof Error ? reason.message : "准备报告读取失败"); });
    return () => controller.abort();
  }, [reportResult?.id, inputSha, reportRetry]);
  const validSelection = parameters.component_kinds.length > 0 && [parameters.model_ids, parameters.chain_keys, parameters.comp_ids].every(value => value === null || value.length > 0) && (parameters.altloc_policy !== "label" || !!parameters.altloc_label);
  const canSubmit = !!file && !!currentOptions && validSelection && tool?.available === true && !tasks.busy;
  async function submit() {
    if (!canSubmit) return;
    const value = await tasks.submit({ tool_id: "structure_prepare", file_id: fileId, parameters });
    if (value) navigate("preparation", { taskId: value.id, fileId });
  }
  const sourceName = tasks.detail?.inputs?.find(item => item.role === "primary")?.name || tasks.detail?.file_id;
  return <div className="preparation-workspace">
    <div className="info-strip"><SlidersHorizontal size={22} /><div><strong>保留原始数据，筛选已有坐标</strong><p>生成独立 prepared.cif 与逐原子修改清单。默认保留全部坐标；附属注释仅保留已验证的支持类别，其余逐项记录省略原因。</p></div><span className={`status-pill ${tool?.available ? "available" : ""}`} data-testid="preparation-tool-availability">{toolLoading ? "检查工具…" : tool?.available ? "本地工具可用" : "工具暂不可用"}</span></div>
    {(toolError || (!toolLoading && !tool?.available)) && <div className="inline-error" role="alert"><span>{toolError || tool?.unavailable_reason || "结构准备工具尚未就绪，已有任务结果仍可查看。"}</span><button className="text-button" onClick={() => setToolRetry(value => value + 1)}>重新检查准备工具</button></div>}
    {!structures.length ? <section className="panel empty"><FolderOpen size={29} /><h3>添加需要处理的结构文件</h3><p>上传 PDB 或 mmCIF，再明确选择保留的模型、完整链与坐标组分。</p><button className="button primary" onClick={() => navigate("files")}>上传结构文件</button></section> : <section className="panel preparation-submit"><div className="section-heading"><div><h2>结构准备参数</h2><p>筛选条件取交集；结果与源数据分别保存</p></div></div><div className="preparation-input"><label>输入结构<select aria-label="准备输入文件" value={fileId} disabled={tasks.busy} onChange={event => { setFileId(event.target.value); navigate("preparation", { fileId: event.target.value }); }}>{structures.map(item => <option key={item.id} value={item.id}>{item.name} · v{item.version} · {item.format === "cif" ? "mmCIF" : "PDB"}</option>)}</select></label>{file && <div><span>原始输入 SHA-256</span><code>{file.sha256}</code></div>}</div>
      {optionsError && <div className="inline-error" role="alert"><span>{optionsError}</span><button className="text-button" onClick={() => setOptionsRetry(value => value + 1)}>重新读取准备选项</button></div>}
      {!currentOptions && !optionsError && <div className="empty small"><LoaderCircle className="spin" /><p>核验源文件并枚举完整链与组分…</p></div>}
      {currentOptions && <><PreparationForm key={fileId} options={currentOptions} parameters={parameters} change={setParameters} disabled={tasks.busy} />{!validSelection && <p className="preparation-invalid" role="status">请在每个启用的筛选范围中至少保留一项；指定构象时必须选择标签。</p>}{!!currentOptions.warnings.length && <details className="preparation-option-warnings"><summary>源文件检查提示（{currentOptions.warnings.length}）</summary>{currentOptions.warnings.map((warning, index) => <p key={index}>{warning}</p>)}</details>}<div className="preparation-submit-bottom"><p>最多 100,000 个源原子记录；不加氢、不修复缺失位点、不改变方向或占有率。完整坐标与编号保留规则见结果报告。</p><button className="button primary" disabled={!canSubmit} onClick={() => void submit()}>{tasks.busy ? <LoaderCircle className="spin" size={15} /> : <Play size={15} />}生成派生结构</button></div></>}
    </section>}
    {tasks.error && <div className="inline-error" role="alert"><span>{tasks.error}</span><button className="text-button" onClick={tasks.retry}>重试准备任务读取</button></div>}
    <section className="panel preparation-history"><div className="section-heading"><div><h2>结构准备历史 <span className="count-tag">{tasks.total}</span></h2><p>当前项目 · 参数、坐标结果与修改清单</p></div><button className="icon-button" aria-label="刷新准备任务" onClick={tasks.retry}><RefreshCw size={16} /></button></div><div className="alignment-history-select"><label>历史准备任务<select aria-label="历史准备任务" value={tasks.selectedId} onChange={event => { const value = tasks.historyTasks.find(item => item.id === event.target.value); if (value) { tasks.selectTask(value.id); navigate("preparation", { taskId: value.id, fileId: value.file_id }); } }}><option value="">{tasks.loading ? "读取历史任务…" : "选择准备任务"}</option>{tasks.historyTasks.map(item => <option key={item.id} value={item.id}>{taskDate(item.created_at)} · {taskLabels[item.status] || item.status} · {taskInputNames(item, files)}</option>)}</select></label>{!tasks.loading && !tasks.tasks.length && <p>尚无结构准备记录。默认全部保留，也可明确筛选后提交。</p>}</div><TaskPagination tasks={tasks} /></section>
    {reportError && <div className="inline-error" role="alert"><span>{reportError}</span><button className="text-button" onClick={() => setReportRetry(value => value + 1)}>重新读取准备报告</button></div>}
    {reportResult && !report && !reportError && <div className="panel empty small"><LoaderCircle className="spin" /><p>读取原子修改与注释处理记录…</p></div>}
    {report && tasks.detail && <div className="preparation-results" data-testid="preparation-results" data-task-id={tasks.detail.id}>
      <section className="alignment-result-heading"><div><span className="eyebrow teal">DERIVED STRUCTURE</span><h2>派生坐标与修改记录</h2><p>{sourceName} · {report.tool.name} {report.tool.version}</p></div><span className="status-pill available"><ShieldCheck size={12} /> 原始输入可追溯</span></section>
      <div className="preparation-metrics" data-testid="preparation-metrics"><div><span>源原子记录</span><strong data-testid="preparation-input-atoms">{report.metrics.input_atoms}</strong></div><div><span>保留原子记录</span><strong data-testid="preparation-output-atoms">{report.metrics.output_atoms}</strong></div><div><span>删除原子记录</span><strong data-testid="preparation-removed-atoms">{report.metrics.removed_atoms}</strong></div><div><span>模型 · 源 → 派生</span><strong>{report.metrics.input_models}<small>→ {report.metrics.output_models}</small></strong></div><div><span>完整链 · 源 → 派生</span><strong>{report.metrics.input_chains}<small>→ {report.metrics.output_chains}</small></strong></div></div>
      <div className="panel preparation-result-provenance"><div><strong>原始输入 SHA-256</strong><code data-testid="preparation-original-sha">{report.input.sha256}</code></div><div><strong>prepared.cif SHA-256</strong><code data-testid="preparation-derived-sha">{structureResult?.sha256 || "未返回坐标结果"}</code></div>{structureResult && <a className="button" href={structureResult.download_url}><ArrowDownToLine size={14} />下载派生 mmCIF</a>}</div>
      <p className="science-method"><Info size={14} />派生 mmCIF 是已有坐标的筛选结果；输出保留原子的替代标签，不新增坐标。PDB 转换时派生字段及 serial 映射例外、遗漏的附属注释均见下方清单，不代表坐标修复或可直接提交数据库。</p>
      {structureResult && <PreparedStructureView key={structureResult.id} result={structureResult} projectId={projectId} taskId={tasks.detail.id} navigate={navigate} savedView={savedView} />}
      <details className="panel provenance-details"><summary>本次实际参数</summary><pre>{JSON.stringify(report.parameters, null, 2)}</pre></details>
      <PreparationReportView key={reportResult?.id} report={report} mappingResult={mappingResult} />
    </div>}
    {(tasks.selectedId || tasks.detail) && <TaskDetails task={tasks.detail} files={files} selectedId={tasks.selectedId} busy={tasks.busy} cancel={() => void tasks.cancel()} navigate={navigate} preparation />}
  </div>;
}
