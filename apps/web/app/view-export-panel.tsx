"use client";
import { useEffect, useRef, useState } from "react";
import { ArrowDownToLine, Camera, CheckCircle2, FolderOpen, LoaderCircle, Save, Upload } from "lucide-react";
import { scienceApi, type Navigate } from "./science-types";
import { downloadBlob, parseViewState, validateCaptureOptions, type CaptureOptions, type SavedView, type ViewCapture, type ViewSource, type ViewState } from "./view-state";

export default function ViewExportPanel({ source, modelId, ready, locked, restored, restoreImage, capture, restore, navigate }: { source: ViewSource; modelId: string; ready: boolean; locked: boolean; restored?: string; restoreImage?: CaptureOptions; capture: (options: CaptureOptions, signal: AbortSignal) => Promise<ViewCapture>; restore: (state: ViewState) => void; navigate: Navigate }) {
  const [width, setWidth] = useState(1600); const [height, setHeight] = useState(1200); const [transparent, setTransparent] = useState(false);
  const [title, setTitle] = useState(`${source.name} · Model ${modelId}`);
  const [snapshot, setSnapshot] = useState<ViewCapture | null>(null); const [preview, setPreview] = useState("");
  const [working, setWorking] = useState<"capture" | "save" | "import" | null>(null); const [error, setError] = useState(""); const [saved, setSaved] = useState<SavedView | null>(null);
  const generation = useRef(0); const controller = useRef<AbortController | null>(null); const input = useRef<HTMLInputElement>(null);
  const identity = `${source.project_id}:${source.file_id}:${source.result_id}:${source.sha256}:${modelId}`;
  useEffect(() => { generation.current++; controller.current?.abort(); setSnapshot(null); setError(""); setSaved(null); setWorking(null); setTitle(`${source.name} · Model ${modelId}`); return () => { generation.current++; controller.current?.abort(); }; }, [identity]);
  useEffect(() => { if (!snapshot) { setPreview(""); return; } const url = URL.createObjectURL(snapshot.png); setPreview(url); return () => URL.revokeObjectURL(url); }, [snapshot]);
  useEffect(() => { if (restored && restoreImage) { setWidth(restoreImage.width); setHeight(restoreImage.height); setTransparent(restoreImage.transparent); } }, [restored]);
  async function createCapture() {
    if (!ready || locked || working) return;
    const token = generation.current; const abort = new AbortController(); controller.current = abort; setWorking("capture"); setError("");
    try { const options = { width, height, transparent }; validateCaptureOptions(options); const value = await capture(options, abort.signal); if (token !== generation.current || abort.signal.aborted) return; setSnapshot(value); setSaved(null); }
    catch (reason) { if (token === generation.current) setError(abort.signal.aborted ? "已取消当前导出；可重新生成。" : reason instanceof Error ? reason.message : "PNG 导出失败，请重试。"); }
    finally { if (token === generation.current) { setWorking(null); controller.current = null; } }
  }
  async function save() {
    if (!snapshot || working || locked || !title.trim()) return;
    const token = generation.current; const abort = new AbortController(); controller.current = abort; setWorking("save"); setError("");
    try {
      const body = new FormData(); body.append("project_id", source.project_id); body.append("title", title.trim()); body.append("state", JSON.stringify(snapshot.state)); body.append("image", snapshot.png, "view.png");
      const value = await scienceApi<SavedView>("/view-exports", { method: "POST", body, signal: abort.signal });
      if (token !== generation.current || abort.signal.aborted) return;
      if (value.project_id !== source.project_id || value.capture_id !== snapshot.state.capture_id) throw new Error("保存结果不属于当前项目或捕获记录。");
      setSaved(value);
    } catch (reason) { if (token === generation.current) setError(abort.signal.aborted ? "保存请求已取消；服务可能已完成保存，可到科学绘图刷新确认。" : reason instanceof Error ? reason.message : "保存失败，请重试。"); }
    finally { if (token === generation.current) { setWorking(null); controller.current = null; } }
  }
  async function importState(file: File | undefined) {
    if (!file || working || locked) return;
    const token = generation.current; setWorking("import"); setError("");
    try {
      if (file.size > 2 * 1024 * 1024) throw new Error("视图 JSON 超过 2 MiB 限制。");
      const state = parseViewState(JSON.parse(await file.text())); if (token !== generation.current) return;
      restore(state); setWidth(state.image.width); setHeight(state.image.height); setTransparent(state.image.transparent);
    } catch (reason) { if (token === generation.current) setError(reason instanceof Error ? reason.message : "视图 JSON 无效。"); }
    finally { if (token === generation.current) setWorking(null); if (input.current) input.current.value = ""; }
  }
  const unavailable = !!working || locked;
  return <section className="view-export-panel" data-testid="view-export-panel"><div className="section-heading"><div><h2 tabIndex={-1}><Camera size={16} aria-hidden="true" />三维视图导出</h2><p>浏览器实际渲染 · PNG 与同次捕获的状态 JSON</p></div><button className="text-button" onClick={() => navigate("figures", {})}><FolderOpen size={14} />查看项目绘图</button></div>
    <fieldset disabled={unavailable} className="view-export-fields"><label>导出宽度<input aria-label="导出宽度" type="number" min={256} max={4096} step={1} value={Number.isNaN(width) ? "" : width} onChange={event => setWidth(event.target.valueAsNumber)} /></label><span>×</span><label>导出高度<input aria-label="导出高度" type="number" min={256} max={4096} step={1} value={Number.isNaN(height) ? "" : height} onChange={event => setHeight(event.target.valueAsNumber)} /></label><label className="view-transparent"><input aria-label="导出透明背景" type="checkbox" checked={transparent} onChange={event => setTransparent(event.target.checked)} />透明背景</label><button className="button primary" disabled={!ready} onClick={() => void createCapture()}>{working === "capture" ? <LoaderCircle size={14} className="spin" /> : <Camera size={14} />}生成图片预览</button><label className="button view-import"><Upload size={14} />恢复 JSON<input ref={input} className="sr-only" type="file" accept=".json,application/json" aria-label="导入视图状态 JSON" data-testid="view-state-import" onChange={event => void importState(event.target.files?.[0])} /></label></fieldset>
    <p className="view-export-note">每边 256–4096 px，总像素 ≤ 8,388,608；PNG ≤ 8 MiB。按导出尺寸取景，请检查预览。图像不包含网页文字；图注所需来源、模型与方法保存在 JSON。相同版本可恢复参数，跨 GPU 不保证逐像素一致。</p>
    {working && <div className="view-working" role="status"><LoaderCircle size={14} className="spin" />{working === "capture" ? "正在固定镜头并渲染；结束前请勿更改视图。" : working === "save" ? "正在核验并保存到项目…" : "正在校验视图 JSON…"}{working !== "import" && <button className="text-button" onClick={() => controller.current?.abort()}>{working === "capture" ? "取消当前导出" : "取消保存请求"}</button>}</div>}
    {error && <div className="inline-error" role="alert"><span>{error}</span><button className="text-button" onClick={() => setError("")}>关闭导出提示</button></div>}
    {restored && <p className="view-restored" role="status" data-testid="view-restore-status" data-capture-id={restored}><CheckCircle2 size={14} />视图已恢复：模型、实际原子选择与完整镜头已应用。</p>}
    {snapshot && preview && <div className="view-capture" data-testid="view-capture" data-capture-id={snapshot.state.capture_id}><div className="view-preview-checker"><img src={preview} alt={`${snapshot.state.source.name}，模型 ${snapshot.state.model.id} 的实际 PNG 捕获`} data-testid="view-export-preview" width={snapshot.state.image.width} height={snapshot.state.image.height} /></div><div className="view-capture-meta"><strong>{snapshot.state.image.width} × {snapshot.state.image.height} px · {snapshot.state.image.transparent ? "透明 PNG" : snapshot.state.display.background} · Model {snapshot.state.model.id}</strong><p>{snapshot.state.source.kind === "prepared" ? "准备派生坐标" : "原始结构"} · {snapshot.state.model.atom_count} 个模型坐标记录 · 选择 {snapshot.state.selection.count} 个原子</p><code>PNG SHA-256 {snapshot.state.image.sha256}</code><code>来源 SHA-256 {snapshot.state.source.sha256}</code></div><div className="view-capture-actions"><button className="button" onClick={() => downloadBlob(snapshot.png, `structuralab-${snapshot.state.capture_id}.png`)}><ArrowDownToLine size={14} />下载 PNG</button><button className="button" onClick={() => downloadBlob(new Blob([JSON.stringify(snapshot.state, null, 2)], { type: "application/json" }), `structuralab-${snapshot.state.capture_id}.json`)}><ArrowDownToLine size={14} />下载视图 JSON</button></div><div className="view-save"><label>视图名称<input aria-label="视图名称" maxLength={120} value={title} disabled={unavailable || !!saved} onChange={event => setTitle(event.target.value)} /></label><button className="button primary" disabled={unavailable || !title.trim() || !!saved} onClick={() => void save()}><Save size={14} />保存到项目</button></div>{saved && <div className="view-saved" data-testid="view-saved" data-view-id={saved.id}><CheckCircle2 size={14} />已保存 PNG、状态与溯源记录。<button className="text-button" onClick={() => navigate("figures", { viewId: saved.id })}>打开保存的视图</button></div>}</div>}
  </section>;
}
