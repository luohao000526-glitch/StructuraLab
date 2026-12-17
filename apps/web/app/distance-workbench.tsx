"use client";
import DistanceResult, { readDistanceResult } from "./distance-result";
import { useEffect, useState } from "react";
import { LoaderCircle, Play, RefreshCw, Ruler } from "lucide-react";
import { scienceApi, taskLabels, type ScientificFile, type Navigate } from "./science-types";
import { type AtomOptions, type DistanceParameters, type DistanceReport } from "./iteration-types";
import AtomPairForm, { validAtomPair } from "./atom-pair-form";
import { useProjectTasks } from "./use-project-tasks";
import TaskPagination from "./task-pagination";
import TaskDetails, { taskDate, taskInputNames } from "./task-details";
type Props = { projectId: string; file: ScientificFile; files: ScientificFile[]; taskId?: string; openSignal?: number; navigate: Navigate; locked?: boolean };

export default function DistanceWorkbench(props: Props) {
  const [open, setOpen] = useState(!!props.taskId || Boolean(props.openSignal));
  useEffect(() => { if (props.taskId) setOpen(true); }, [props.taskId]);
  useEffect(() => { if (props.openSignal) setOpen(true); }, [props.openSignal]);
  return <details className="panel distance-workspace" open={open} onToggle={event => setOpen(event.currentTarget.open)}><summary><Ruler size={18} /><span>两原子测距<small>同一原始文件、同一模型 · 独立任务与三维定位</small></span></summary>{open && <DistancePanel {...props} />}</details>;
}
function DistancePanel({ projectId, file, files, taskId, navigate, locked }: Props) {
  const [options, setOptions] = useState<AtomOptions | null>(null); const [error, setError] = useState(""); const [retry, setRetry] = useState(0);
  const [parameters, setParameters] = useState<DistanceParameters>({ model_id: "", atom_a_index: 0, atom_b_index: 0 });
  const tasks = useProjectTasks(projectId, taskId, "atom_distance");
  const [loaded, setLoaded] = useState<{ id: string; report: DistanceReport } | null>(null); const [reportError, setReportError] = useState(""); const [reportRetry, setReportRetry] = useState(0);
  const result = tasks.detail?.status === "completed" ? tasks.detail.results.find(value => value.name === "distance.json") : undefined;
  const report = loaded?.id === result?.id ? loaded?.report : null;
  const currentOptions = options?.input.sha256 === file.sha256 && (!options.input.file_id || options.input.file_id === file.id) ? options : null;
  const historyFile = files.find(value => value.id === tasks.detail?.file_id);
  useEffect(() => {
    const controller = new AbortController(); setOptions(null); setError(""); setParameters({ model_id: "", atom_a_index: 0, atom_b_index: 0 });
    void scienceApi<AtomOptions>(`/files/${file.id}/atom-options?project_id=${encodeURIComponent(projectId)}`, { signal: controller.signal }).then(value => { if (!controller.signal.aborted) { if (value.schema_version !== 1 || value.input.sha256 !== file.sha256 || value.input.file_id && value.input.file_id !== file.id) throw new Error("原子目录与当前输入身份不一致。"); setOptions(value); } }).catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [file.id, file.sha256, projectId, retry]);
  useEffect(() => {
    setLoaded(null); setReportError(""); if (!result || !tasks.detail) return;
    const controller = new AbortController(); const expectedSha = tasks.detail.input_sha256;
    void readDistanceResult(result.id, expectedSha, controller.signal).then(value => {
      if (controller.signal.aborted) return;
      setLoaded({ id: result.id, report: value });
    }).catch(reason => { if (!controller.signal.aborted) setReportError(reason.message); });
    return () => controller.abort();
  }, [result?.id, tasks.detail?.input_sha256, reportRetry]);
  async function submit() { if (!validAtomPair(currentOptions, parameters) || tasks.busy || locked) return; const task = await tasks.submit({ tool_id: "atom_distance", file_id: file.id, parameters }); if (task) navigate("explorer", { fileId: file.id, taskId: task.id }); }
  return <div className="distance-body"><div className="distance-input-source"><strong>测距输入：{file.name} · v{file.version}</strong><code>{file.sha256}</code></div>
    {error && <div className="inline-error" role="alert">{error}<button className="text-button" onClick={() => setRetry(value => value + 1)}>重新读取原子目录</button></div>}
    {!currentOptions && !error && <div className="empty small"><LoaderCircle className="spin" /><p>按源记录顺序读取精确原子目录…</p></div>}
    {currentOptions && <><AtomPairForm options={currentOptions} value={parameters} change={setParameters} disabled={tasks.busy || locked} /><div className="distance-submit"><p>使用源坐标的欧氏距离，单位 Å。不使用叠合坐标、周期边界或晶体最短像；选定后按源原子记录计算；占有率仅供参考，不参与计算。不同 altloc 可能并不同时存在。</p><button className="button primary" disabled={!validAtomPair(currentOptions, parameters) || tasks.busy || locked} onClick={() => void submit()}>{tasks.busy ? <LoaderCircle className="spin" size={15} /> : <Play size={15} />}创建测距任务</button></div></>}
    {tasks.error && <div className="inline-error" role="alert">{tasks.error}<button className="text-button" onClick={tasks.retry}>重试测距任务读取</button></div>}
    <div className="distance-history"><label>历史测距任务<select aria-label="历史测距任务" value={tasks.selectedId} onChange={event => { const task = tasks.historyTasks.find(value => value.id === event.target.value); if (task) { tasks.selectTask(task.id); navigate("explorer", { fileId: task.file_id, taskId: task.id }); } }}><option value="">{tasks.loading ? "读取测距历史…" : "选择历史测距"}</option>{tasks.historyTasks.map(task => <option key={task.id} value={task.id}>{taskDate(task.created_at)} · {taskLabels[task.status]} · {taskInputNames(task, files)}</option>)}</select></label><button className="icon-button" aria-label="刷新测距历史" onClick={tasks.retry}><RefreshCw size={16} /></button></div>
    <TaskPagination tasks={tasks} />
    {reportError && <div className="inline-error" role="alert">{reportError}<button className="text-button" onClick={() => setReportRetry(value => value + 1)}>重新读取测距结果</button></div>}
    {result && !report && !reportError && <div className="empty small"><LoaderCircle className="spin" /><p>读取源坐标测距结果…</p></div>}
    {report && tasks.detail && <DistanceResult report={report} taskId={tasks.detail.id} fileId={tasks.detail.file_id} historyFile={historyFile} />}
    {(tasks.selectedId || tasks.detail) && <TaskDetails task={tasks.detail} files={files} selectedId={tasks.selectedId} busy={tasks.busy} cancel={() => void tasks.cancel()} navigate={navigate} distance />}
  </div>;
}
