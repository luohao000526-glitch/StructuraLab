"use client";
import { useEffect, useState } from "react";
import { LoaderCircle, RefreshCw } from "lucide-react";
import { scienceApi, type Navigate, type RouteContext, type ScientificFile } from "./science-types";
import { parseViewState, type SavedView } from "./view-state";
import StructureWorkbench from "./structure-workbench";
import PreparationWorkbench from "./preparation-workbench";

export default function SavedViewWorkspace({ projectId, viewId, mode, context, files, navigate }: { projectId: string; viewId: string; mode: string; context: RouteContext; files: ScientificFile[]; navigate: Navigate }) {
  const [loaded, setLoaded] = useState<{ id: string; value: SavedView } | null>(null); const [error, setError] = useState(""); const [retry, setRetry] = useState(0);
  useEffect(() => {
    setLoaded(null); setError(""); if (!projectId) return; const controller = new AbortController();
    void scienceApi<SavedView>(`/view-exports/${encodeURIComponent(viewId)}?project_id=${encodeURIComponent(projectId)}`, { signal: controller.signal }).then(value => {
      if (controller.signal.aborted) return; const state = parseViewState(value.state);
      if (value.id !== viewId || value.project_id !== projectId || state.source.project_id !== projectId) throw new Error("保存视图不属于当前项目。");
      if ((mode === "preparation") !== (state.source.kind === "prepared")) throw new Error("此视图的原始 / 派生来源与当前模块不匹配，请从科学绘图重新打开。");
      if ((context.fileId && context.fileId !== state.source.file_id) || (context.taskId && context.taskId !== state.source.task_id)) throw new Error("链接指定的文件或任务与保存视图不一致，未替换来源。");
      setLoaded({ id: viewId, value: { ...value, state } });
    }).catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "保存视图读取失败。"); });
    return () => controller.abort();
  }, [projectId, viewId, mode, context.fileId, context.taskId, retry]);
  const record = loaded?.id === viewId ? loaded.value : null;
  if (error) return <section className="panel saved-view-error"><div className="inline-error" role="alert"><span>{error}</span></div><button className="button" onClick={() => setRetry(value => value + 1)}><RefreshCw size={14} />重新读取保存视图</button><button className="text-button" onClick={() => navigate("figures", {})}>返回科学绘图</button></section>;
  if (!record) return <section className="panel empty"><LoaderCircle size={25} className="spin" /><p>核验保存视图与当前项目来源…</p></section>;
  return <div className="saved-view-workspace"><div className="info-strip"><div><strong>恢复保存视图：{record.title}</strong><p>恢复完成前会重新核验坐标 SHA、模型、选择索引与镜头。</p></div><button className="text-button" onClick={() => navigate("figures", { viewId: record.id })}>返回保存记录</button></div>{record.state.source.kind === "prepared" ? <PreparationWorkbench key={record.id} projectId={projectId} files={files} taskId={record.state.source.task_id!} initialFileId={record.state.source.file_id} savedView={record} navigate={navigate} /> : <StructureWorkbench key={record.id} projectId={projectId} files={files} mode={mode as "explorer" | "visualization"} initialFileId={record.state.source.file_id} savedView={record} navigate={navigate} />}</div>;
}
