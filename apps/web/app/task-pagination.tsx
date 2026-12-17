"use client";
import { ChevronDown, LoaderCircle } from "lucide-react";
export default function TaskPagination({ tasks }: { tasks: { tasks: { id: string }[]; total: number; hasMore: boolean; loading: boolean; loadingMore: boolean; loadMore: () => void; paginationNotice: string; pinned: { id: string } | null } }) {
  return <div className="task-pagination" data-testid="task-pagination" data-loaded={tasks.tasks.length} data-total={tasks.total} aria-busy={tasks.loadingMore}>
    <div><span>{tasks.loading ? "正在读取任务列表…" : `已加载 ${tasks.tasks.length} / 本次列表共 ${tasks.total}`}</span><small>新任务在刷新列表后加入；已加载页保持同一成员范围。</small>{tasks.pinned && <small data-testid="task-pinned-note">当前直达任务独立显示，不计入本次已加载数量。</small>}</div>
    {tasks.hasMore && <button className="button" disabled={tasks.loading || tasks.loadingMore} onClick={tasks.loadMore}>{tasks.loadingMore ? <LoaderCircle className="spin" size={15} /> : <ChevronDown size={15} />}加载更多任务</button>}
    {tasks.paginationNotice && <p role="status" data-testid="task-pagination-notice">{tasks.paginationNotice}</p>}
  </div>;
}
