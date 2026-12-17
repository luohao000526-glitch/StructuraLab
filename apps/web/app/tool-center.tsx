"use client";

import { useMemo, useRef, useState, type MouseEvent } from "react";
import { ArrowUpRight, BookOpen, Check, ChevronRight, ListFilter, Search, X, type LucideIcon } from "lucide-react";
import "./method-atlas.css";

export type ToolCard = { id: string; title: string; en: string; description: string; keywords: string; icon: LucideIcon; status: "available" | "limited" | "planned"; statusLabel: string };
type Props = { tools: ToolCard[]; navigate: (id: string) => void };
type Status = "all" | ToolCard["status"];
const filters: { id: Status; label: string }[] = [
  { id: "all", label: "全部工具" }, { id: "available", label: "已就绪" },
  { id: "limited", label: "环境待就绪" }, { id: "planned", label: "规划中" },
];
const sections = [
  { id: "inspect", title: "导入与观察", en: "Inspect", ids: ["files", "explorer", "visualization"] },
  { id: "compute", title: "准备与计算", en: "Compute", ids: ["preparation", "sequence", "alignment"] },
  { id: "record", title: "结果与记录", en: "Record", ids: ["figures", "workflow"] },
  { id: "planned", title: "后续规划", en: "Roadmap", ids: ["analysis", "literature"] },
];
function getSection(tool: ToolCard) {
  return sections.find(section => section.ids.includes(tool.id))?.id ?? (tool.status === "planned" ? "planned" : "compute");
}
function StatusMark({ state }: { state: ToolCard["status"] }) {
  if (state === "available") return <Check size={12} aria-hidden="true" />;
  return <i aria-hidden="true" />;
}
function SignalStrip({ counts }: { counts: Record<ToolCard["status"], number> }) {
  const total = counts.available + counts.limited + counts.planned;
  const label = `当前结果：已就绪 ${counts.available}，环境待就绪 ${counts.limited}，规划中 ${counts.planned}`;
  return <div className="method-signal" role="img" aria-label={label} title={label}>
    <div key={`${counts.available}/${counts.limited}/${counts.planned}`} className="method-bars">
      {(["available", "limited", "planned"] as const).map(state => counts[state] > 0 && <span key={state}
        data-state={state} style={{ flexGrow: counts[state] }} />)}
      {!total && <span className="method-signal-empty" />}
    </div>
    <span aria-hidden="true">就绪 {counts.available} / 待就绪 {counts.limited} / 规划 {counts.planned}</span>
  </div>;
}
function navigateLink(event: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (!event.defaultPrevented && event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
    event.preventDefault(); action();
  }
}

export default function ToolCenter({ tools, navigate }: Props) {
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<Status>("all");
  const [section, setSection] = useState("all");
  const input = useRef<HTMLInputElement>(null);
  const catalogue = useMemo(() => tools.map(tool => ({
    tool, section: getSection(tool),
    terms: [tool.title, tool.en, tool.description, tool.keywords].join(" ").toLowerCase(),
  })), [tools]);
  const term = query.trim().toLowerCase();
  const visible = catalogue.filter(item => (section === "all" || item.section === section) &&
    (status === "all" || item.tool.status === status) && item.terms.includes(term));
  const visibleCounts = visible.reduce((sum, item) => { sum[item.tool.status]++; return sum; }, { available: 0, limited: 0, planned: 0 });
  const groups = [{ id: "all", title: "全部方法", count: tools.length }, ...sections.map(item => ({
    id: item.id, title: item.title, count: catalogue.filter(row => row.section === item.id).length,
  }))];
  function reset() { setQuery(""); setSection("all"); setStatus("all"); input.current?.focus(); }

  return <div className="tool-center method-atlas">
    <aside className="atlas-index" aria-label="方法分类">
      <div className="atlas-index-title"><BookOpen size={19} aria-hidden="true" /><h2>方法索引</h2></div>
      <div className="atlas-index-list" role="group" aria-label="选择研究步骤">
        {groups.map(group => <button type="button" key={group.id} aria-pressed={section === group.id} onClick={() => setSection(group.id)}>
          <span>{group.title}</span><span className="atlas-tally">{group.count}</span>
        </button>)}
      </div>
      <label className="atlas-mobile-select"><span>研究步骤</span>
        <select name="tool-section" value={section} onChange={event => setSection(event.target.value)}>
          {groups.map(group => <option value={group.id} key={group.id}>{group.title}（{group.count}）</option>)}
        </select>
      </label>
      <p className="atlas-index-note">从原始数据开始，按研究步骤查找入口。每种方法的环境状态单独标注。</p>
    </aside>
    <div className="atlas-directory">
      <section className="atlas-controls" aria-label="工具筛选">
        <div className="atlas-query">
          <Search size={19} aria-hidden="true" /><input ref={input} type="search" name="tool-query" autoComplete="off" aria-label="搜索工具" spellCheck={false} value={query} onChange={event => setQuery(event.target.value)} placeholder="搜索工具或方法，例如 MAFFT…" />
          {query && <button type="button" aria-label="清空工具搜索" onClick={() => {setQuery(""); input.current?.focus();}}><X size={16} aria-hidden="true" /></button>}
        </div>
        <div className="atlas-toolbar">
          <div className="tool-filters" role="group" aria-label="工具状态"><ListFilter size={16} aria-hidden="true" />
            {filters.map(filter => <button type="button" className={status === filter.id ? "selected" : undefined} aria-pressed={status === filter.id} key={filter.id} onClick={() => setStatus(filter.id)}>{filter.label}</button>)}
          </div>
          <span className="atlas-found" role="status">找到 <b>{visible.length}</b> 个工具</span>
        </div>
        <SignalStrip counts={visibleCounts} />
      </section>
      {sections.map((group, index) => {
        const rows = visible.filter(item => item.section === group.id).sort((a, b) => group.ids.indexOf(a.tool.id) - group.ids.indexOf(b.tool.id));
        if (!rows.length) return null;
        return <section key={group.id} className="atlas-section" aria-labelledby={`catalogue-${group.id}`}>
          <header className="atlas-section-head"><span className="atlas-number" aria-hidden="true">0{index + 1}</span><h2 id={`catalogue-${group.id}`}>{group.title}</h2><span lang="en" aria-hidden="true">{group.en}</span></header>
          <div className="atlas-rows">{rows.map(({ tool }) => <a key={tool.id} href={`#${tool.id}`} onClick={event => navigateLink(event, () => navigate(tool.id))} data-testid="tool-card" data-tool-id={tool.id} data-tool-status={tool.status} className={`tool-card atlas-row ${tool.status !== "planned" ? "enabled" : "planned"}`}>
            <span className="atlas-symbol"><tool.icon size={21} strokeWidth={1.65} aria-hidden="true" /></span>
            <div className="atlas-main"><h3>{tool.title}</h3><span className="atlas-method-name" lang="en">{tool.en}</span><p>{tool.description}</p></div>
            <span className={`atlas-state atlas-state-${tool.status}`}><StatusMark state={tool.status} />{tool.statusLabel}</span>
            <span className="method-row-arrow" aria-hidden="true">{tool.status === "planned" ? <ChevronRight size={17} /> : <ArrowUpRight size={18} />}</span>
          </a>)}</div>
        </section>;
      })}
      {!visible.length && <section className="atlas-empty" data-testid="tool-empty"><Search size={26} aria-hidden="true" /><h3>没有匹配的工具</h3><p>试试其他关键词，或清除当前分类与状态筛选。</p><button type="button" className="button" onClick={reset}>重置工具筛选</button></section>}
    </div>
  </div>;
}
