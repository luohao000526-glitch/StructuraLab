"use client";

import { useMemo, useState, type ReactNode } from "react";
import { ArrowDownToLine, LoaderCircle } from "lucide-react";
import type { ProjectFile } from "./iteration-types";

export const sources: Record<string, string> = { unknown: "未声明", experimental: "实验结构 / 数据", predicted: "计算预测" };
export const formatLabels: Record<string, string> = { pdb: "PDB", cif: "mmCIF", fasta: "FASTA" };

export function bytes(size: number) { if (size < 1024) return `${size} B`; if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`; return `${(size / 1024 / 1024).toFixed(1)} MB`; }
const timeFormat = new Intl.DateTimeFormat("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
function date(value: string) { const time = new Date(value); return Number.isNaN(time.getTime()) ? "—" : timeFormat.format(time); }
const pageSize = 50;
const collator = new Intl.Collator("zh-CN", {numeric:true});
type Props = {
  files:ProjectFile[]; hasFiles:boolean; compact:boolean; loading:boolean; selectedId?:string;
  open:(file:ProjectFile) => void; hashCounts:ReadonlyMap<string,number>; filterKey:string;
  toolbar?:ReactNode; toolbarEnd?:ReactNode;
  canAdd:boolean; add:() => void; select:(file:ProjectFile) => void;
};

// Explicit allowlist. No coordinate text, file contents, paths or project descriptions in the export.
function saveManifest(files:ProjectFile[]) {
  const items = files.map(({name,format,version,size,sha256,created_at,source_type}) =>
    ({name,format,version,size,sha256,created_at,source_type}));
  const blob = new Blob([JSON.stringify({schema:"StructuraLab/file-list/v1",files:items},null,2)], {type:"application/json"});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "StructuraLab-files.json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

export default function ProjectFileTable({files, hasFiles, compact, loading, selectedId, canAdd, add, select, open, hashCounts, filterKey, toolbar, toolbarEnd}: Props) {
  const [sort, setSort] = useState("latest");
  const [cursor, move] = useState<{filterKey:string;page:number} | null>(null);
  const manual = cursor?.filterKey === filterKey ? cursor.page : null;
  const setManual = (page:number | null) => move(page === null ? null : {filterKey, page});
  const sorted = useMemo(() => {
    if (sort === "latest") return files;
    return [...files].sort((a,b) => sort === "size" ? b.size-a.size : collator.compare(a.name,b.name));
  }, [files, sort]);
  const pages = Math.max(1, Math.ceil(sorted.length/pageSize));
  const startPage = selectedId && !compact ? Math.floor(sorted.findIndex(f => f.id === selectedId)/pageSize) : 0;
  const page = Math.min(pages-1,Math.max(0,manual ?? startPage));
  const offset = compact ? 0 : page*pageSize;
  const displayedFiles = sorted.slice(offset,offset+(compact ? 5 : pageSize));
  return <div className="file-list" data-testid="file-list">
    {!compact && <div className="file-actions" role="group" aria-label="项目文件筛选与操作">
      {toolbar}
      <select disabled={!sorted.length} aria-label="文件排序" value={sort} onChange={e=>{setSort(e.target.value);setManual(null);}}>
        <option value="latest">最近上传</option><option value="name">按文件名</option><option value="size">从大到小</option>
      </select>
      <button disabled={!sorted.length} className="text-button" title="导出全部筛选结果的文件名、版本和 SHA-256 等元数据" onClick={()=>saveManifest(sorted)}>导出清单 · JSON</button>
      {toolbarEnd}
      {pages>1 && <div className="file-pages">
        <button className="text-button" onClick={()=>setManual(page-1)} disabled={!page}>上一页</button>
        <span aria-live="polite">{offset+1}–{offset+displayedFiles.length} / {sorted.length}</span>
        <button className="text-button" onClick={()=>setManual(page+1)} disabled={page>=pages-1}>下一页</button>
      </div>}
    </div>}
    {loading ? <p className="file-empty" role="status"><LoaderCircle className="spin" size={15} aria-hidden="true" />正在读取文件…</p> : displayedFiles.length === 0 ? <div className="file-empty"><strong>{hasFiles ? "没有匹配项" : "还没有文件"}</strong><span>{hasFiles ? "清除部分筛选条件后再试。" : "选择本地文件或拖入数据。原始文件会按版本保存。"}</span>{compact && !hasFiles && <button className="text-button" onClick={add} disabled={!canAdd}>添加文件</button>}</div> : <div className="table-scroll"><table><thead><tr><th scope="col">文件名称</th><th scope="col">格式</th>{!compact && <th scope="col">来源声明</th>}<th scope="col">大小</th><th scope="col">上传时间</th><th scope="col"><span className="sr-only">操作</span></th></tr></thead><tbody>{displayedFiles.map(file => <tr key={file.id} data-selected={selectedId === file.id}>
      <td><button className="file-name" title={file.name} onClick={() => select(file)}><span><strong>{file.name}</strong><small>v{file.version}{!compact && (hashCounts.get(file.sha256) || 0) > 1 && <b className="file-copies">同内容 ×{hashCounts.get(file.sha256)}</b>}</small></span></button></td>
      <td><span className={`format-tag ${file.format}`}>{formatLabels[file.format] || file.format}</span></td>
      {!compact && <td className="subtle nowrap">{sources[file.source_type] || "未声明"}</td>}
      <td className="subtle nowrap">{bytes(file.size)}</td><td className="subtle nowrap">{date(file.created_at)}</td>
      <td><div className="file-row-tools">{!compact && <button type="button" className="text-button" aria-label={(file.format === "fasta" ? "打开序列 " : "打开三维视图 ")+file.name+" v"+file.version} onClick={() => open(file)}>{file.format === "fasta" ? "打开序列" : "看三维"}</button>}<a className="icon-button" href={`/api/files/${file.id}/download`} title={`下载 ${file.name}`} aria-label={`下载 ${file.name}`}><ArrowDownToLine size={16} /></a></div></td>
    </tr>)}</tbody></table></div>}
  </div>;
}
