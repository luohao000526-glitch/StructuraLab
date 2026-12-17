"use client";
import { useEffect, useState } from "react";
import { ArrowRight, Clock3, LoaderCircle, RefreshCw } from "lucide-react";
import { emptyTaskCounts, scienceApi, taskDestination, taskLabels, toolLabels, type Navigate, type ScientificFile, type TaskSummary, type TaskSummaryPage, type TaskStatusCounts } from "./science-types";
import { taskDate, taskInputNames } from "./task-details";

export default function DashboardTasks({ projectId, files, navigate }: { projectId: string; files: ScientificFile[]; navigate: Navigate }) {
  const [tasks, setTasks] = useState<TaskSummary[]>([]);
  const [counts, setCounts] = useState<TaskStatusCounts>(emptyTaskCounts);
  const [total, setTotal] = useState(0);
  const [health, setHealth] = useState<{ worker: string; worker_error: string | null } | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    setTasks([]); setCounts(emptyTaskCounts()); setTotal(0); setHealth(null); setError(""); setLoading(true);
    if (!projectId) { setLoading(false); return; }
    const controller = new AbortController(); let timer: ReturnType<typeof setTimeout> | undefined;
    let pending = false;
    const read = async () => {
      if (pending || document.hidden || controller.signal.aborted) return;
      pending = true;
      let delay = 10000;
      try {
        const [values, status] = await Promise.all([scienceApi<TaskSummaryPage>(`/task-summaries?project_id=${encodeURIComponent(projectId)}&limit=5`, { signal: controller.signal }), scienceApi<{ worker: string; worker_error: string | null }>("/health", { signal: controller.signal })]);
        if (controller.signal.aborted) return;
        if (values.items.some(value => value.project_id !== projectId)) throw new Error("任务摘要不属于当前项目。"); const c = values.status_counts;
        delay = c.queued + c.cancelling + c.running ? 5000 : 30000;
        setTasks(values.items); setCounts(values.status_counts); setTotal(values.total); setHealth(status); setError("");
      } catch (reason) { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "任务状态读取失败"); }
      finally {
        pending = false;
        if (!controller.signal.aborted) {
          setLoading(false);
          if (!document.hidden) timer = setTimeout(read, delay);
        }
      }
    };
    const resume = () => { clearTimeout(timer); if (!document.hidden) void read(); };
    document.addEventListener("visibilitychange",resume);
    void read();
    return () => {
      controller.abort();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange",resume);
    };
  }, [projectId, retry]);
  const active = counts.queued + counts.running + counts.cancelling;
  const failed = counts.failed;
  const completed = counts.completed;
  return <section className="panel dashboard-tasks" data-testid="dashboard-tasks"><div className="section-heading"><div><h2>最近任务</h2><p>当前项目的运行状态与分析记录</p></div><button className="text-button" onClick={() => navigate("workflow", {})}>全部任务<ArrowRight size={15} /></button></div><div className="dashboard-task-health"><span data-testid="worker-health"><i className="online-dot" data-online={health?.worker === "running"} />Worker：{health ? health.worker === "running" ? "运行正常" : health.worker === "disabled" ? "未启动" : "已停止" : "状态未知"}</span><span>全部 <strong data-testid="dashboard-task-total">{total}</strong></span><span>进行中 <strong data-testid="dashboard-task-active">{active}</strong></span><span>已完成 <strong data-testid="dashboard-task-completed">{completed}</strong></span><span>失败 <strong data-testid="dashboard-task-failed">{failed}</strong></span><span>已取消 <strong data-testid="dashboard-task-cancelled">{counts.cancelled}</strong></span><span>已中断 <strong data-testid="dashboard-task-interrupted">{counts.interrupted}</strong></span><button className="icon-button" aria-label="刷新首页任务" onClick={() => setRetry(value => value + 1)}><RefreshCw size={14} /></button></div>{health?.worker_error && <p className="inline-error">Worker：{health.worker_error}</p>}{error && <div className="inline-error" role="alert">{error}<button className="text-button" onClick={() => setRetry(value => value + 1)}>重新读取任务</button></div>}{loading ? <div className="empty small"><LoaderCircle className="spin" /></div> : tasks.length ? <div className="dashboard-task-list">{tasks.slice(0, 5).map(task => <button key={task.id} className="dashboard-task-row" data-testid="dashboard-task-row" data-task-id={task.id} onClick={() => navigate(taskDestination(task.tool_id), { taskId: task.id, fileId: task.file_id })}><Clock3 size={16} /><span><strong>{toolLabels[task.tool_id] || task.tool_id}</strong><small>{taskInputNames(task, files)}</small></span><time>{taskDate(task.created_at)}</time><span className={`task-status ${task.status}`}>{taskLabels[task.status] || task.status}</span><ArrowRight size={14} /></button>)}</div> : <div className="empty small"><Clock3 size={26} /><p>还没有分析记录。结构报告、序列统计、结构比对和 MAFFT 结果均会保存在这里。</p></div>}</section>;
}
