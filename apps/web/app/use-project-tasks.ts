"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { activeTaskStates, emptyTaskCounts, ScienceApiError, scienceApi, type TaskRecord, type TaskSummary, type TaskSummaryPage } from "./science-types";
const taskNotFound = "当前项目中找不到指定任务。可选择下方已有任务。";
type Page = { cursor: string; value: TaskSummaryPage };
function summary(task: TaskRecord): TaskSummary {
  return { id: task.id, project_id: task.project_id, file_id: task.file_id, reference_file_id: task.reference_file_id ?? null, tool_id: task.tool_id, tool_version: task.tool_version, status: task.status as TaskSummary["status"], input_sha256: task.input_sha256, created_at: task.created_at, started_at: task.started_at, finished_at: task.finished_at, inputs: task.inputs || [] };
}
/** Summary membership and selected details have separate request leases. */
export function useProjectTasks(projectId: string, requestedId?: string, toolId?: string) {
  const [pages, setPages] = useState<Page[]>([]); const pagesRef = useRef<Page[]>([]);
  const [selected, setSelected] = useState(requestedId || ""); const selectedId = requestedId || selected;
  const [detail, setDetail] = useState<TaskRecord | null>(null);
  const [loading, setLoading] = useState(true); const [loadingMore, setLoadingMore] = useState(false); const [busy, setBusy] = useState(false);
  const [listError, setListError] = useState(""); const [detailError, setDetailError] = useState(""); const [actionError, setActionError] = useState(""); const [paginationNotice, setPaginationNotice] = useState("");
  const [retryEpoch, setRetryEpoch] = useState(0);
  const generation = useRef(0); const mounted = useRef(false); const pending = useRef(false);
  const listRequest = useRef(0); const listAbort = useRef<AbortController | null>(null); const listPending = useRef(false);
  const detailRequest = useRef(0); const currentSelection = useRef(selectedId); currentSelection.current = selectedId;
  const requested = useRef(requestedId); requested.current = requestedId;
  const currentScope = useRef({ projectId, toolId }); currentScope.current = { projectId, toolId };
  const current = useCallback((token: number) => mounted.current && generation.current === token && currentScope.current.projectId === projectId && currentScope.current.toolId === toolId, [projectId, toolId]);
  const readPages = useCallback(async function readPages(mode: "new" | "more" | "poll", recovered = false) {
    if (!projectId || (mode !== "new" && listPending.current)) return;
    if (mode === "poll" && document.hidden) return;
    const previous = pagesRef.current; const nextCursor = previous.at(-1)?.value.next_cursor;
    if (mode === "more" && !nextCursor || mode === "poll" && !previous.length) return;
    const token = generation.current; const requestId = ++listRequest.current;
    listAbort.current?.abort(); const abort = new AbortController(); listAbort.current = abort; listPending.current = true;
    const alive = () => current(token) && listRequest.current === requestId && !abort.signal.aborted;
    if (mode === "new") { pagesRef.current = []; setPages([]); setLoading(true); setLoadingMore(false); if (!recovered) setPaginationNotice(""); }
    if (mode === "more") setLoadingMore(true);
    setListError("");
    try {
      const cursors = mode === "new" ? [undefined] : mode === "more" ? [nextCursor!] :
        previous.filter((page,i) => i === 0 || page.value.items.some(item => activeTaskStates.has(item.status))).map(page => page.cursor);
      const loaded = await Promise.all(cursors.map(async cursor => {
        const query = new URLSearchParams({ project_id: projectId, limit: "50" }); if (toolId) query.set("tool_id", toolId); if (cursor) query.set("cursor", cursor);
        const value = await scienceApi<TaskSummaryPage>(`/task-summaries?${query}`, { signal: abort.signal });
        if (value.items.some(task => task.project_id !== projectId || toolId && task.tool_id !== toolId)) throw new Error("任务摘要不属于当前项目或工具。");
        return { cursor: cursor || value.snapshot_cursor, value };
      }));
      if (!alive()) return;
      // A cursor pins membership. Only the first page has global counts and terminal rows cannot change.
      const updates = new Map(loaded.map(page => [page.cursor,page]));
      const next = mode === "more" ? [...previous, ...loaded] : mode === "poll" ?
        previous.map(page => updates.get(page.cursor) ?? page) : loaded;
      if (mode === "more" && next[0]) next[0] = { ...next[0], value: { ...next[0].value, total: loaded[0].value.total, status_counts: loaded[0].value.status_counts } };
      pagesRef.current = next; setPages(next);
      setSelected(old => requested.current || old || next[0]?.value.items[0]?.id || "");
      if (recovered) setPaginationNotice("原列表范围已失效，已重新加载最新首页。已打开的任务详情保持独立。");
    } catch (reason) {
      if (!alive()) return;
      if (reason instanceof ScienceApiError && reason.status === 409 && mode !== "new") { setPaginationNotice("原列表范围已失效，正在重新读取最新首页…"); await readPages("new", true); }
      else { setListError(reason instanceof Error ? reason.message : "任务列表读取失败"); if (recovered) setPaginationNotice("原列表范围已失效，重新读取未完成。请刷新列表重试。"); }
    } finally { if (alive()) { listPending.current = false; setLoading(false); setLoadingMore(false); } }
  }, [projectId, toolId, current]);
  const refresh = useCallback(() => readPages("new"), [readPages]);
  useEffect(() => {
    mounted.current = true; generation.current++; pending.current = false; listPending.current = false;
    pagesRef.current = []; setPages([]); setSelected(requested.current || ""); setDetail(null); setListError(""); setDetailError(""); setActionError(""); setPaginationNotice(""); setBusy(false); setLoadingMore(false); setLoading(true);
    if (projectId) void refresh(); else setLoading(false);
    return () => { mounted.current = false; generation.current++; listAbort.current?.abort(); listRequest.current++; detailRequest.current++; };
  }, [projectId, toolId, refresh]);
  // Only a successful external creation changes membership; historical routes
  // independently read their details without discarding loaded pages.
  useEffect(() => { const created = (event: Event) => { const value = (event as CustomEvent<{ projectId: string; toolId: string }>).detail; if (value?.projectId === projectId && (!toolId || value.toolId === toolId)) void refresh(); }; window.addEventListener("structuralab:task-created", created); return () => window.removeEventListener("structuralab:task-created", created); }, [projectId, toolId, refresh]);
  const tasks = useMemo(() => Array.from(new Map(pages.flatMap(page => page.value.items).map(task => [task.id, task])).values()), [pages]);
  const counts = pages[0]?.value.status_counts;
  const hasActive = !!counts && counts.queued + counts.running + counts.cancelling > 0 || !!detail && detail.id === selectedId && activeTaskStates.has(detail.status);
  useEffect(() => {
    if (!hasActive) return;
    let timer: ReturnType<typeof setInterval> | undefined;
    const poll = () => void readPages("poll");
    const resume = () => {
      clearInterval(timer);
      if (!document.hidden) { poll(); timer = setInterval(poll,2200); }
    };
    if (!document.hidden) timer = setInterval(poll,2200);
    document.addEventListener("visibilitychange",resume);
    return () => { clearInterval(timer); document.removeEventListener("visibilitychange",resume); };
  }, [hasActive, readPages]);
  useEffect(() => {
    setDetail(null); setDetailError("");
    if (!selectedId || !projectId) return;
    const token = generation.current; const abort = new AbortController(); let alive = true; let timer: ReturnType<typeof setTimeout> | undefined;
    let paused = false;
    const read = async () => {
      if (document.hidden) { paused = true; return; }
      paused = false;
      const requestId = ++detailRequest.current;
      const valid = () => alive && current(token) && detailRequest.current === requestId && currentSelection.current === selectedId && !abort.signal.aborted;
      try {
        const value = await scienceApi<TaskRecord>(`/tasks/${selectedId}`, { signal: abort.signal });
        if (!valid()) return;
        if (value.project_id !== projectId || toolId && value.tool_id !== toolId) throw new ScienceApiError(taskNotFound, 404);
        setDetail(value); setDetailError("");
        if (activeTaskStates.has(value.status)) timer = setTimeout(read, 1200);
      } catch (reason) {
        if (!valid()) return;
        setDetail(null); setDetailError(reason instanceof ScienceApiError && reason.status === 404 ? taskNotFound : reason instanceof Error ? reason.message : "任务详情读取失败");
        if (!(reason instanceof ScienceApiError && [404, 409, 422].includes(reason.status))) timer = setTimeout(read, 3000);
      }
    };
    const resume = () => { if (paused && !document.hidden) void read(); };
    document.addEventListener("visibilitychange",resume);
    void read();
    return () => {
      alive = false;
      abort.abort();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange",resume);
    };
  }, [selectedId, projectId, toolId, current, retryEpoch]);
  useEffect(() => { setActionError(""); }, [selectedId]);
  const retry = useCallback(() => { setActionError(""); setRetryEpoch(value => value + 1); void refresh(); }, [refresh]);
  async function submit(body: Record<string, unknown>) {
    if (pending.current || !projectId) return null;
    const token = generation.current; pending.current = true; setBusy(true); setActionError("");
    try {
      const value = await scienceApi<TaskRecord>("/tasks", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!current(token)) return null;
      if (value.project_id !== projectId || toolId && value.tool_id !== toolId) throw new Error("任务项目或工具与当前工作区不一致。");
      setSelected(value.id); void refresh(); return value;
    } catch (reason) { if (current(token)) setActionError(reason instanceof Error ? reason.message : "任务提交失败"); return null; }
    finally { if (current(token)) { pending.current = false; setBusy(false); } }
  }
  async function cancel() {
    if (pending.current || !detail) return;
    const token = generation.current; const taskId = detail.id; pending.current = true; setBusy(true); setActionError(""); detailRequest.current++;
    try {
      const value = await scienceApi<TaskRecord>(`/tasks/${taskId}/cancel`, { method: "POST" });
      if (!current(token)) return;
      if (value.project_id !== projectId || toolId && value.tool_id !== toolId) throw new Error("取消响应不属于当前项目或工具。");
      if (currentSelection.current === taskId) { setDetail(value); setRetryEpoch(epoch => epoch + 1); }
      void readPages("poll");
    } catch (reason) { if (current(token)) { setActionError(reason instanceof Error ? reason.message : "取消失败"); setRetryEpoch(epoch => epoch + 1); } }
    finally { if (current(token)) { pending.current = false; setBusy(false); } }
  }
  const visibleDetail = detail?.id === selectedId && detail.project_id === projectId && (!toolId || detail.tool_id === toolId) ? detail : null;
  const pinned = visibleDetail && !tasks.some(task => task.id === visibleDetail.id) ? summary(visibleDetail) : null;
  return { tasks, historyTasks: pinned ? [pinned, ...tasks] : tasks, pinned, selectedId, selectTask: setSelected, detail: visibleDetail, loading, loadingMore, hasMore: !!pages.at(-1)?.value.next_cursor, total: pages[0]?.value.total ?? 0, statusCounts: pages[0]?.value.status_counts ?? emptyTaskCounts(), paginationNotice, loadMore: () => void readPages("more"), busy, error: actionError || detailError || listError, refresh, retry, submit, cancel };
}
