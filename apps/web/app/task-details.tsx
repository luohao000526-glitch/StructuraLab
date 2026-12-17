"use client";
import { ArrowDownToLine, Dna, Layers3, SlidersHorizontal, Square, Terminal } from "lucide-react";
import { activeTaskStates, taskLabels, toolLabels, taskDestination, type ScientificFile, type TaskRecord, type Navigate } from "./science-types";

export const taskDate = (value: string | null) => value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "—";
export function taskInputNames(task: Pick<TaskRecord, "inputs" | "file_id">, files: ScientificFile[]) {
  return task.inputs?.length ? task.inputs.map(input => input.name).join(" ↔ ") : files.find(file => file.id === task.file_id)?.name || task.file_id;
}

export default function TaskDetails({ task, files, selectedId, busy, cancel, navigate, alignment = false, msa = false, preparation = false, distance = false }: { task: TaskRecord | null; files: ScientificFile[]; selectedId: string; busy: boolean; cancel: () => void; navigate: Navigate; alignment?: boolean; msa?: boolean; preparation?: boolean; distance?: boolean }) {
  if (!task) return <section className="panel task-detail"><div className="empty"><Terminal size={30} /><h3>{selectedId ? "读取任务详情…" : "任务详情与运行记录"}</h3><p>选择任务查看输入、日志与结果。</p></div></section>;
  const inputs = task.inputs?.length ? task.inputs : [{ role: "primary", file_id: task.file_id, sha256: task.input_sha256, name: files.find(file => file.id === task.file_id)?.name || task.file_id, format: "", version: 0 }];
  const roleLabels: Record<string, string> = { primary: "输入文件", mobile: "移动结构 Mobile", reference: "参考结构 Reference" };
  return <section className="panel task-detail"><div className="section-heading"><div><h2>{toolLabels[task.tool_id] || task.tool_id}</h2><p className="task-id">{task.id}</p></div><span className={`task-status ${task.status}`} data-testid="task-status">{taskLabels[task.status] || task.status}</span></div><div className="task-detail-body">
    <dl className="task-metadata"><div><dt>工具版本</dt><dd>{task.tool_id} · {task.tool_version}</dd></div><div><dt>开始时间</dt><dd>{taskDate(task.started_at)}</dd></div><div><dt>结束时间</dt><dd>{taskDate(task.finished_at)}</dd></div></dl>
    <div className="task-inputs" data-testid="task-inputs">{inputs.map(input => <div key={input.role} className="task-input"><div><strong>{roleLabels[input.role] || input.role}</strong><span>{input.name}{input.version ? ` · v${input.version}` : ""}</span></div><code>{input.sha256}</code></div>)}</div>
    <div className="task-parameters"><span>参数</span><code>{JSON.stringify(task.parameters)}</code></div>
    {!activeTaskStates.has(task.status) && ["completed", "failed", "cancelled", "interrupted"].includes(task.status) && <button className="button reuse-task-entry" onClick={() => navigate(taskDestination(task.tool_id), { taskId: task.id, fileId: task.file_id, draftTaskId: task.id })}><SlidersHorizontal size={15} />复用参数为新任务</button>}
    {task.reuse && <div className="task-reuse-origin" data-testid="task-reuse-origin"><p>由历史任务复用 · {task.reuse.parameters_changed ? "参数已修改" : "沿用原参数"} · 原工具版本 {task.reuse.source_tool_version}</p><button className="text-button" onClick={() => navigate("workflow", { taskId: task.reuse!.source_task_id, fileId: task.file_id })}>查看来源任务 {task.reuse.source_task_id}</button></div>}
    {task.tool_id === "atom_distance" && !distance && <button className="button alignment-link" onClick={() => navigate("explorer", { taskId: task.id, fileId: task.file_id })}>打开测距结果</button>}
    {task.tool_id === "usalign_pairwise" && !alignment && <button className="button alignment-link" onClick={() => navigate("alignment", { taskId: task.id })}><Layers3 size={15} />打开比对与叠合结果</button>}
    {task.tool_id === "mafft_msa" && !msa && <button className="button alignment-link" onClick={() => navigate("sequence", { taskId: task.id, fileId: task.file_id })}><Dna size={15} />打开多序列比对结果</button>}
    {task.tool_id === "structure_prepare" && !preparation && <button className="button alignment-link" onClick={() => navigate("preparation", { taskId: task.id, fileId: task.file_id })}><SlidersHorizontal size={15} />打开结构准备结果</button>}
    {activeTaskStates.has(task.status) && <div className="cancel-task"><p>取消会在计算阶段边界生效；外部比对进程会随任务停止。</p><button className="button" disabled={busy || task.status === "cancelling"} onClick={cancel}><Square size={13} />取消任务</button></div>}
    {task.error && <div className="inline-error" role="alert">{task.error}</div>}
    <h3 className="task-section-title">运行日志</h3><div className="task-logs" data-testid="task-logs">{task.logs.length ? task.logs.map((entry, index) => <div key={index}><time>{taskDate(entry.timestamp)}</time><span className={`log-${entry.level.toLowerCase()}`}>[{entry.level}] {entry.message}</span></div>) : <p>等待 Worker 写入日志…</p>}</div>
    <h3 className="task-section-title">结果文件 <span className="count-tag">{task.results.length}</span></h3>{task.results.length ? task.results.map(result => <div key={result.id} className="result-file"><div><strong>{result.name}</strong><small>{result.size.toLocaleString()} bytes{result.format ? ` · ${result.format}` : ""}</small><code>{result.sha256}</code></div><a className="button" href={result.download_url} aria-label={`下载结果 ${result.name}`}><ArrowDownToLine size={15} />下载</a></div>) : <p className="result-pending">{task.status === "completed" ? "该任务未返回结果文件。" : "成功完成后显示结果与校验值。"}</p>}
  </div></section>;
}
