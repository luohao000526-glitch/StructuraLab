"use client";

import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { ArrowUpRight, FileCode2, Folder, Search, X, type LucideIcon } from "lucide-react";
import "./command-index.css";

export type CommandEntry = {
  id: string;
  kind: "module" | "file" | "project";
  title: string;
  detail: string;
  keywords: string;
  icon?: LucideIcon;
  disabled?: boolean;
  onSelect: () => void;
};

type Props = { entries: CommandEntry[]; projectName: string; filesLoading: boolean; returnFocus: HTMLElement | null; onClose: () => void };
const kindLabels = { module: "模块", file: "当前项目文件", project: "切换项目" };

export default function CommandPalette({ entries, projectName, filesLoading, returnFocus, onClose }: Props) {
  const [query, setQuery] = useState("");
  const [scope, setScope] = useState<CommandEntry["kind"] | "all">("all");
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const dialog = useRef<HTMLDivElement>(null);
  const composing = useRef(false);
  const listId = useId();
  const normalized = query.trim().toLocaleLowerCase();
  const matches = useMemo(() => entries.filter(entry =>
    (scope === "all" || entry.kind === scope) &&
    (!normalized || `${entry.title} ${entry.detail} ${entry.keywords}`.toLocaleLowerCase().includes(normalized))
  ), [entries, normalized, scope]);
  const visible = matches.slice(0, 80);
  const selectedIndex = Math.min(active, Math.max(0, visible.length - 1));

  useEffect(() => {
    const previous = returnFocus;
    const frame = requestAnimationFrame(() => input.current?.focus());
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      cancelAnimationFrame(frame);
      document.body.style.overflow = previousOverflow;
      const target = previous?.isConnected ? previous : document.querySelector<HTMLButtonElement>('[aria-label="打开全局搜索"]');
      target?.focus({ preventScroll: true });
    };
  }, [returnFocus]);
  useEffect(() => {
    dialog.current?.querySelector(`[data-command-index="${selectedIndex}"]`)?.scrollIntoView({ block: "nearest", behavior: "instant" });
  }, [selectedIndex, scope, normalized]);

  function choose(entry: CommandEntry | undefined) {
    if (!entry || entry.disabled || composing.current) return;
    onClose();
    entry.onSelect();
  }
  function keyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.nativeEvent.isComposing || composing.current || event.keyCode === 229) { event.stopPropagation(); return; }
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); onClose(); return; }
    if (event.key === "Tab") {
      const controls = Array.from(dialog.current?.querySelectorAll<HTMLElement>('input, select, button:not([disabled]):not([tabindex="-1"])') || []);
      const first = controls[0]; const last = controls.at(-1);
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
      return;
    }
    if (event.target !== input.current) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (visible.length) setActive((selectedIndex + (event.key === "ArrowDown" ? 1 : -1) + visible.length) % visible.length);
    }
    if (event.key === "Enter") { event.preventDefault(); choose(visible[selectedIndex]); }
  }

  return <div className="command-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <div className="command-palette" ref={dialog} role="dialog" aria-modal="true" aria-labelledby={`${listId}-title`} onKeyDown={keyDown} data-testid="command-palette">
      <div className="command-heading"><div><span className="eyebrow" lang="en">Atlas index</span><h2 id={`${listId}-title`}>搜索与跳转</h2></div><button className="icon-button" aria-label="关闭全局搜索" onClick={onClose}><X aria-hidden="true" size={19} /></button></div>
      <div className="index-query"><div className="command-input"><Search aria-hidden="true" size={20} /><input ref={input} name="workspace-query" autoComplete="off" spellCheck={false} role="combobox" aria-label="搜索模块、当前项目文件或项目" aria-expanded="true" aria-autocomplete="list" aria-controls={listId} aria-activedescendant={visible.length ? `${listId}-${selectedIndex}` : undefined} placeholder="模块、文件名或项目名称…" value={query} onChange={event => { setQuery(event.target.value); setActive(0); }} onCompositionStart={() => { composing.current = true; }} onCompositionEnd={() => { composing.current = false; }} /></div>
        <label className="index-filter"><span>范围</span><select name="search-scope" aria-label="搜索范围" value={scope} onChange={event => { setScope(event.target.value as typeof scope); setActive(0); input.current?.focus(); }}><option value="all">全部</option><option value="module">模块</option><option value="file">当前项目文件</option><option value="project">项目</option></select></label>
      </div>
      <div className="command-scope"><span><span className="file-dot pdb" />{projectName || "尚未选择项目"}</span><span>{filesLoading ? "正在读取当前项目文件…" : "文件仅限当前项目"}</span></div>
      <div className="command-results" role="listbox" aria-label="搜索结果" id={listId}>
        {visible.map((entry, index) => {
          const Icon = entry.icon || (entry.kind === "file" ? FileCode2 : Folder);
          return <button key={entry.id} id={`${listId}-${index}`} role="option" aria-selected={index === selectedIndex} aria-disabled={entry.disabled || undefined} tabIndex={-1} className="command-result" data-command-index={index} data-command-kind={entry.kind} data-testid="command-result" onMouseEnter={() => setActive(index)} onClick={() => choose(entry)}><span className="command-symbol"><Icon size={18} /></span><span className="command-result-copy"><strong>{entry.title}</strong><small>{entry.detail}</small></span><span className="command-kind">{kindLabels[entry.kind]}</span><ArrowUpRight size={15} /></button>;
        })}
        {!visible.length && <div className="empty command-empty"><Search size={28} /><h3>没有找到匹配项</h3><p>试试模块中英文名称、文件格式或项目名称。</p></div>}
      </div>
      <div className="command-footer"><span aria-live="polite">{matches.length} 个结果{matches.length > visible.length ? " · 显示前 80 项，请输入更多关键词" : ""}</span><span><kbd>↑↓</kbd> 选择 <kbd>Enter</kbd> 打开 <kbd>Esc</kbd> 关闭</span></div>
    </div>
  </div>;
}
