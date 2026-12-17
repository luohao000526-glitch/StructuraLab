"use client";
import { useEffect, useState } from "react";
import { Dna, Info, LoaderCircle, Play, RefreshCw, ShieldCheck } from "lucide-react";
import { scienceApi, taskLabels, type MsaReport, type MsaSequenceType, type Navigate, type ScientificFile, type ToolDefinition } from "./science-types";
import { useProjectTasks } from "./use-project-tasks";
import TaskPagination from "./task-pagination";
import TaskDetails, { taskDate, taskInputNames } from "./task-details";
import MsaBrowser from "./msa-browser";

const typeLabels = { protein: "蛋白质 Protein", dna: "DNA", rna: "RNA" };
export default function MsaWorkbench({ files, fileId, selectFile, projectId, navigate, taskId }: { files: ScientificFile[]; fileId: string; selectFile: (id: string) => void; projectId: string; navigate: Navigate; taskId?: string }) {
  const [sequenceType, setSequenceType] = useState<MsaSequenceType | "">("");
  const [tool, setTool] = useState<ToolDefinition | null>(null);
  const [toolLoading, setToolLoading] = useState(true);
  const [toolError, setToolError] = useState("");
  const [toolRetry, setToolRetry] = useState(0);
  const tasks = useProjectTasks(projectId, taskId, "mafft_msa");
  const [report, setReport] = useState<MsaReport | null>(null);
  const [reportError, setReportError] = useState("");
  const [reportRetry, setReportRetry] = useState(0);
  const file = files.find(item => item.id === fileId);
  const reportResult = tasks.detail?.status === "completed" ? tasks.detail.results.find(item => item.name === "msa.json") : undefined;
  const inputSha = tasks.detail?.input_sha256;
  useEffect(() => { setSequenceType(""); }, [fileId]);
  useEffect(() => {
    const controller = new AbortController(); setToolLoading(true);
    void scienceApi<ToolDefinition[]>("/tools", { signal: controller.signal }).then(values => { if (!controller.signal.aborted) { setTool(values.find(item => item.tool_id === "mafft_msa") || null); setToolError(""); } }).catch(reason => { if (!controller.signal.aborted) setToolError(reason.message); }).finally(() => { if (!controller.signal.aborted) setToolLoading(false); });
    return () => controller.abort();
  }, [toolRetry]);
  useEffect(() => {
    setReport(null); setReportError(""); if (!reportResult) return;
    const controller = new AbortController();
    void scienceApi<MsaReport>(`/results/${reportResult.id}/raw`, { signal: controller.signal }).then(value => {
      if (controller.signal.aborted) return;
      if (value.schema_version !== "1" || value.input.sha256 !== inputSha || value.records.length !== value.metrics.sequence_count || !value.records.length || value.columns.length !== value.metrics.column_count || value.metrics.column_count < 1 || value.records.some(record => record.aligned_sequence.length !== value.metrics.column_count || record.alignment_to_source.length !== value.metrics.column_count || record.source_to_alignment.length !== record.source_length)) throw new Error("比对报告的版本、输入校验值或位置映射长度不一致，已停止显示。");
      setReport(value);
    }).catch(reason => { if (!controller.signal.aborted) setReportError(reason instanceof Error ? reason.message : "比对报告读取失败"); });
    return () => controller.abort();
  }, [reportResult?.id, inputSha, reportRetry]);
  async function submit() {
    if (!file || !sequenceType || tool?.available !== true || tasks.busy) return;
    const value = await tasks.submit({ tool_id: "mafft_msa", file_id: fileId, parameters: { sequence_type: sequenceType, strategy: "fft-ns-2", threads: 1, preserve_case: true } });
    if (value) navigate("sequence", { taskId: value.id, fileId });
  }
  const reportInputName = tasks.detail?.inputs?.find(input => input.role === "primary")?.name || files.find(item => item.id === report?.input.file_id)?.name;
  const actualStrategy = report && typeof report.execution.reported_strategy === "string" ? report.execution.reported_strategy : "详见方法记录";
  return <div className="msa-workspace">
    <section className="panel msa-submit"><div className="section-heading"><div><h2><Dna size={18} />MAFFT 多序列比对</h2><p>一个多记录 FASTA · 明确声明序列类型 · 请求 FFT-NS-2 策略</p></div><span className={`status-pill ${tool?.available ? "available" : ""}`} data-testid="msa-tool-availability">{toolLoading ? "检查运行环境…" : tool?.available ? "本地工具可用" : "工具暂不可用"}</span></div>
      <div className="msa-submit-form"><label>MAFFT 输入文件<select aria-label="MAFFT 输入文件" value={fileId} onChange={event => selectFile(event.target.value)}>{files.length ? files.map(item => <option key={item.id} value={item.id}>{item.name} · v{item.version}</option>) : <option value="">请先上传 FASTA</option>}</select></label><label>序列类型<select aria-label="MAFFT 序列类型" value={sequenceType} onChange={event => setSequenceType(event.target.value as MsaSequenceType | "")}><option value="">请选择类型，不自动推断</option>{Object.entries(typeLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label><button className="button primary" disabled={!file || !sequenceType || tool?.available !== true || tasks.busy} onClick={() => void submit()}>{tasks.busy ? <LoaderCircle className="spin" size={15} /> : <Play size={15} />}运行多序列比对</button></div>
      <div className="msa-policy"><Info size={16} /><div><p><strong>请求 FFT-NS-2 · 1 线程 · 保留原始大小写</strong>；请求 2 次导引树构建、0 次迭代细化，保持输入记录顺序。恰好 2 条序列时，MAFFT 内部减少为一次导引树构建，并实际报告 FFT-NS-1；结果单独记录请求策略与实际策略。最长运行 120 秒。</p><p>2–100 条序列，每条 1–5,000 个符号，总计不超过 50,000；标题最多 1,000 字符，输出不超过 1,000,000 个比对单元格。</p><p>输入必须未比对：拒绝空位 - / .、终止符 *、数字和序列内部空格；DNA 不接受 U，RNA 不接受 T。不会翻译、裁剪、替换字符或反向互补。</p>{sequenceType === "protein" && <p>蛋白质接受 A–Z；B / Z / J / X / U / O 的歧义或非标准打分限制会记录在报告中。</p>}<small>文件切换后需重新声明类型。ACGT 等共享字母无法证明分子类型；类型完全由你选择。</small></div></div>
      {(toolError || (!toolLoading && !tool?.available)) && <div className="inline-error" role="alert">{toolError || tool?.unavailable_reason || "本地 MAFFT 运行环境尚未就绪，已有结果仍可查看。"}<button className="text-button" onClick={() => setToolRetry(value => value + 1)}>重新检查 MAFFT</button></div>}
    </section>
    {tasks.error && <div className="inline-error" role="alert">{tasks.error}<button className="text-button" onClick={tasks.retry}>重试 MSA 任务读取</button></div>}
    <section className="panel msa-history"><div className="section-heading"><div><h2>多序列比对历史 <span className="count-tag">{tasks.total}</span></h2><p>当前项目的 MAFFT 任务、日志与持久化结果</p></div><button className="icon-button" aria-label="刷新 MSA 任务" onClick={tasks.retry}><RefreshCw size={16} /></button></div><div className="alignment-history-select"><label>历史 MSA 任务<select aria-label="历史 MSA 任务" value={tasks.selectedId} onChange={event => { const value = tasks.historyTasks.find(item => item.id === event.target.value); if (value) { tasks.selectTask(value.id); navigate("sequence", { taskId: value.id, fileId: value.file_id }); } }}><option value="">{tasks.loading ? "读取历史任务…" : "选择 MAFFT 任务"}</option>{tasks.historyTasks.map(item => <option key={item.id} value={item.id}>{taskDate(item.created_at)} · {taskLabels[item.status] || item.status} · {taskInputNames(item, files)}</option>)}</select></label>{!tasks.tasks.length && !tasks.loading && <p>尚无 MAFFT 记录。选择序列类型后创建第一项任务。</p>}</div><TaskPagination tasks={tasks} /></section>
    {reportError && <div className="inline-error" role="alert">{reportError}<button className="text-button" onClick={() => setReportRetry(value => value + 1)}>重新读取 MSA 报告</button></div>}
    {reportResult && !report && !reportError && <div className="panel empty small"><LoaderCircle className="spin" /><p>读取比对字符与双向位置映射…</p></div>}
    {report && <div className="msa-results" data-testid="msa-results" data-task-id={tasks.detail?.id}>
      <section className="alignment-result-heading"><div><span className="eyebrow teal">MULTIPLE SEQUENCE ALIGNMENT</span><h2>真实比对字符与原始位置</h2><p>{report.tool.name} · {report.tool.version} · {typeLabels[report.parameters.sequence_type]}</p><p data-testid="msa-actual-strategy">请求策略：FFT-NS-2 · 实际策略：{actualStrategy}</p></div><span className="status-pill available"><ShieldCheck size={12} /> 输入 SHA-256 已核验</span></section>
      <div className="panel msa-input-source">历史任务输入：<strong>{reportInputName || report.input.file_id || "FASTA"}</strong><code data-testid="msa-input-sha">{report.input.sha256}</code></div>
      <div className="msa-metrics" data-testid="msa-metrics"><div><span>序列记录</span><strong data-testid="msa-sequence-count">{report.metrics.sequence_count}</strong></div><div><span>比对列</span><strong data-testid="msa-column-count">{report.metrics.column_count}</strong></div><div><span>原始字符</span><strong>{report.metrics.total_source_symbols}</strong></div><div><span>空位单元格</span><strong>{report.metrics.gap_count}<small>{(report.metrics.gap_fraction * 100).toFixed(2)}%</small></strong></div></div>
      <MsaBrowser key={reportResult?.id} report={report} />
      <details className="panel provenance-details msa-provenance"><summary>输入文件与方法记录</summary><p>{reportInputName || report.input.file_id || "FASTA 输入"}</p><code>{report.input.sha256}</code><p>{report.method}</p><p>报告保留每条原始完整标题、大小写与记录顺序；下载的 alignment.fasta 使用唯一 row_id，原始标题见 sequence_metadata.csv。</p><p>alignment.fasta 是包含空位的派生比对结果，不会覆盖输入，也不能作为本版未比对 FASTA 自动重新导入。</p><p>位置映射可下载 position_mapping.csv；空位的 source_position 字段为空，is_gap 为 true。</p></details>
      {!!(report.warnings.length || report.limitations.length) && <section className="panel science-warnings"><h3>方法警告与限制</h3>{[...report.warnings, ...report.limitations].map((warning, index) => <p key={index}>{warning}</p>)}</section>}
    </div>}
    {(tasks.selectedId || tasks.detail) && <TaskDetails task={tasks.detail} files={files} selectedId={tasks.selectedId} busy={tasks.busy} cancel={() => void tasks.cancel()} navigate={navigate} msa />}
  </div>;
}
