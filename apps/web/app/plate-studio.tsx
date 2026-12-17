"use client";
import { useEffect, useRef, useState } from "react";
import { ArrowDownToLine, ArrowLeft, ChevronLeft, ChevronRight, LoaderCircle } from "lucide-react";
import { scienceApi, type Navigate } from "./science-types";
import { viewArtifactUrl, type ViewSummary } from "./view-state";
import { projectLabPath, recordLabPath, type LabListing, type LabRow } from "./lab-links";

const templates = { "1x2": { rows: 1, cols: 2 }, "1x3": { rows: 1, cols: 3 }, "2x2": { rows: 2, cols: 2 } } as const;
type Template = keyof typeof templates;
type Slot = { label: string; view_id: string };
type Draft = { title: string; template: Template; slots: Slot[] };
type Source = ViewSummary | { id: string; title: string; source_name: string; width: number; height: number };
type PlateRecord = LabRow & { descriptor: { draft: Draft; panels: { view_id: string; title: string; width: number; height: number; source_name: string; label: string; source_sha256: string; image_sha256: string }[] } };
const blank = (index: number) => ({ label: "ABCD"[index], view_id: "" });

export default function PlateStudio({ projectId, plateId, navigate }: { projectId: string; plateId: string; navigate: Navigate }) {
  const empty = plateId === "new";
  const [record, setRecord] = useState<PlateRecord | null>(null);
  const [draft, setDraft] = useState<Draft>({ title: "", template: "1x2", slots: [blank(0), blank(1)] });
  const [sources, setSources] = useState<Record<string, Source>>({});
  const [visible, setVisible] = useState<Source[]>([]);
  const [offset, setOffset] = useState(0);
  const [reading, setReading] = useState(true);
  const [sourceError, setSourceError] = useState("");
  const [recordError, setRecordError] = useState("");
  const [saveError, setSaveError] = useState("");
  const [saving, setSaving] = useState(false);
  const [retry, setRetry] = useState(0);
  const [history, setHistory] = useState<LabListing | null>(null);
  const [historyOffset, setHistoryOffset] = useState(0);
  const [historyError, setHistoryError] = useState("");
  const [editing, setEditing] = useState(empty);
  const [previewFailed, setPreviewFailed] = useState(false);
  const saveRequest = useRef<AbortController | null>(null);
  const base = projectLabPath(projectId);
  const location = recordLabPath(projectId, plateId);
  useEffect(() => () => { saveRequest.current?.abort(); }, []);
  useEffect(() => {
    if (empty) return;
    const controller = new AbortController(); setRecordError(""); setPreviewFailed(false);
    void scienceApi<PlateRecord>(location, { signal: controller.signal }).then(value => {
      if (controller.signal.aborted) return;
      if (value.kind !== "plate" || value.project_id !== projectId || !templates[value.descriptor.draft.template]) { setRecordError("链接不是本项目的图版。"); return; }
      setRecord(value); setDraft(value.descriptor.draft);
      setSources(old => ({ ...old, ...Object.fromEntries(value.descriptor.panels.map(item => [item.view_id, { ...item, id: item.view_id }])) }));
    }).catch(reason => { if (!controller.signal.aborted) setRecordError(reason.message); });
    return () => controller.abort();
  }, [empty, location, projectId, retry]);
  useEffect(() => {
    if (!editing) return;
    const controller = new AbortController(); setReading(true); setSourceError("");
    void scienceApi<ViewSummary[]>("/view-exports?project_id=" + encodeURIComponent(projectId) + "&offset=" + offset + "&limit=100", { signal: controller.signal })
      .then(values => {
        if (controller.signal.aborted) return;
        if (values.some(value => value.project_id !== projectId)) throw new Error("图件非本项目文件。");
        setVisible(values); setSources(old => ({ ...old, ...Object.fromEntries(values.map(item => [item.id, item])) }));
      })
      .catch(reason => { if (!controller.signal.aborted) setSourceError(reason.message); })
      .finally(() => { if (!controller.signal.aborted) setReading(false); });
    return () => controller.abort();
  }, [editing, offset, projectId, retry]);
  useEffect(() => {
    const controller = new AbortController(); setHistoryError(""); setHistory(null);
    void scienceApi<LabListing>(base + "/lab-records?kind=plate&offset=" + historyOffset, { signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) setHistory(value); })
      .catch(reason => { if (!controller.signal.aborted) setHistoryError(reason.message); });
    return () => controller.abort();
  }, [base, historyOffset, retry]);
  const selected = templates[draft.template];
  const labels = draft.slots.map(slot => slot.label.trim());
  const ready = !reading && !saving && !!draft.title.trim() && draft.slots.every(slot => slot.view_id && slot.label.trim())
    && new Set(labels).size === draft.slots.length;
  const updateSlot = (index: number, fields: Partial<Slot>) => setDraft(prior => ({ ...prior, slots: prior.slots.map((slot, i) => i === index ? { ...slot, ...fields } : slot) }));
  const switchTemplate = (template: Template) => {
    const count = templates[template].rows * templates[template].cols;
    setDraft(old => ({ ...old, template, slots: Array.from({ length: count }, (_, i) => old.slots[i] || blank(i)) }));
  };
  async function save() {
    if (!ready || saveRequest.current) return;
    const controller = new AbortController(); saveRequest.current = controller; setSaving(true); setSaveError("");
    try {
      const value = await scienceApi<LabRow>(base + "/lab-plates", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...draft, title: draft.title.trim(), slots: draft.slots.map(slot => ({ ...slot, label: slot.label.trim() })) }), signal: controller.signal });
      if (!controller.signal.aborted) navigate("figures", { plateId: value.id });
    } catch (reason) { if (!controller.signal.aborted) setSaveError(reason instanceof Error ? reason.message : "未能保存图版。"); }
    finally { if (saveRequest.current === controller) saveRequest.current = null; if (!controller.signal.aborted) setSaving(false); }
  }
  return <div className="plate-workspace">
    <div className="lab-actions"><button type="button" className="text-button" onClick={() => navigate("figures")}><ArrowLeft size={15} />返回已保存视图</button>{!empty && <button type="button" className="button" onClick={() => navigate("figures", { plateId: "new" })}>新建图版</button>}</div>
    <div className="plate-columns">
      <section className="panel lab-record">
        {recordError ? <p className="inline-error" role="alert">{recordError} <button type="button" className="text-button" onClick={() => setRetry(n => n + 1)}>重读记录</button></p>
          : !empty && !record ? <p role="status"><LoaderCircle className="spin" size={16} /> 核对图件与来源…</p>
          : !editing && record ? <div data-testid="saved-plate" data-record-id={record.id}>
            <div className="section-heading"><div><h2>{record.title}</h2><p>保存的图版 · {selected.rows} 行 × {selected.cols} 列</p></div></div>
            <div className="lab-actions"><a className="button" href={"/api" + location + "/svg"}><ArrowDownToLine size={15} />下载可编辑 SVG</a><button type="button" className="text-button" onClick={() => setEditing(true)}>基于此图版另存</button></div>
            <figure className="lab-image">{previewFailed ? <p role="alert">预览无法核验，请重新读取图版。</p> : <img src={"/api" + location + "/svg?download=false"} alt={record.title + "，已保存的图版预览"} onError={() => setPreviewFailed(true)} />}<figcaption>标签、分组和版式是矢量；面板图像仍是原 PNG。</figcaption></figure>
            <details className="lab-metadata"><summary>各面板的来源</summary><ul className="lab-record-list">{record.descriptor.panels.map(item => <li key={item.label}><div><strong>{item.label} · {item.title}</strong><p>{item.source_name} · {item.width} × {item.height} px</p><code>{item.source_sha256}</code></div><button type="button" className="text-button" onClick={() => navigate("figures", { viewId: item.view_id })}>查看原图件</button></li>)}</ul></details>
          </div> : <form className="plate-form" aria-busy={saving} onSubmit={event => { event.preventDefault(); void save(); }}>
            <div className="section-heading"><div><h2>{empty ? "新建图版" : "从已保存图版另存"}</h2><p>从本项目已保存的视图挑选图片。布局和标签可编辑，图片不转成矢量。</p></div></div>
            <fieldset disabled={saving} className="plate-settings">
              <label>标题<input aria-label="图版标题" maxLength={120} value={draft.title} onChange={event => setDraft(old => ({ ...old, title: event.target.value }))} /></label>
              <label>版式<select aria-label="图版版式" value={draft.template} onChange={event => switchTemplate(event.target.value as Template)}><option value="1x2">1 行 × 2 列</option><option value="1x3">1 行 × 3 列</option><option value="2x2">2 行 × 2 列</option></select></label>
            </fieldset>
            {sourceError ? <p className="inline-error" role="alert">{sourceError} <button type="button" className="text-button" onClick={() => setRetry(n => n + 1)}>重读图件</button></p> : reading ? <p role="status">读取可用图件…</p> : visible.length === 0 && !offset && <p>还没有可以选的图件。先在三维视图中生成 PNG，选择“保存到项目”。</p>}
            {(offset > 0 || visible.length === 100) && <div className="lab-actions"><span>可选图件 {offset + (visible.length ? 1 : 0)}–{offset + visible.length}</span><button type="button" className="icon-button" aria-label="图件上一页" disabled={!offset || reading || saving} onClick={() => setOffset(Math.max(0, offset - 100))}><ChevronLeft size={14} /></button><button type="button" className="icon-button" aria-label="图件下一页" disabled={visible.length < 100 || reading || saving} onClick={() => setOffset(offset + 100)}><ChevronRight size={14} /></button></div>}
            <div className={"plate-grid plate-grid-" + selected.cols}>{draft.slots.map((slot, i) => {
              const source = sources[slot.view_id];
              const options = source && !visible.some(value => value.id === source.id) ? [source, ...visible] : visible;
              return <fieldset className="plate-panel" key={i} disabled={saving}>
                <legend>面板 {i + 1}</legend>
                <label>标签<input aria-label={"面板 " + (i + 1) + " 标签"} maxLength={12} value={slot.label} onChange={event => updateSlot(i, { label: event.target.value })} /></label>
                <label>原图件<select aria-label={"面板 " + (i + 1) + " 原图件"} value={slot.view_id} onChange={event => updateSlot(i, { view_id: event.target.value })}><option value="">选择 PNG</option>{options.map(item => <option key={item.id} value={item.id}>{item.title} · {item.source_name}</option>)}</select></label>
                {source ? <img src={viewArtifactUrl(source.id, "view.png", projectId, false)} alt={source.title} /> : <p className="plate-placeholder">尚未选图</p>}
              </fieldset>;
            })}</div>
            {new Set(labels).size < labels.length && <p role="status">每个面板请用不同标签。</p>}
            <div className="lab-actions"><button type="submit" className="button primary" disabled={!ready}>{saving ? "正在核验与保存…" : "保存图版"}</button>{!empty && <button type="button" className="text-button" disabled={saving} onClick={() => { setDraft(record!.descriptor.draft); setEditing(false); }}>取消修改</button>}</div>
            {saveError && <p className="inline-error" role="alert">{saveError}</p>}
          </form>}
      </section>
      <aside className="panel lab-record plate-index" aria-label="已保存的图版"><h3>已保存的图版</h3>{historyError ? <p role="alert">{historyError}</p> : !history ? <p role="status">读取图版…</p> : history.records.length ? <ul className="lab-record-list">{history.records.map(item => <li key={item.id}><button type="button" className="text-button" aria-pressed={plateId === item.id} onClick={() => navigate("figures", { plateId: item.id })}>{item.title}</button></li>)}</ul> : <p>尚无图版。</p>}
      {(historyOffset > 0 || history?.next_offset != null) && <div className="lab-actions"><button className="icon-button" aria-label="图版上一页" disabled={!historyOffset} onClick={() => setHistoryOffset(Math.max(0, historyOffset - 60))}><ChevronLeft size={16} /></button><button className="icon-button" aria-label="图版下一页" disabled={history?.next_offset == null} onClick={() => setHistoryOffset(history?.next_offset ?? 0)}><ChevronRight size={16} /></button></div>}</aside>
    </div>
  </div>;
}

