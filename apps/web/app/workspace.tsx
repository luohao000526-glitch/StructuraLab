"use client";

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent } from "react";
import dynamic from "next/dynamic";
import { Activity, ArrowDownToLine, ArrowRight, Atom, Check, CheckCircle2, ChevronDown, CircleHelp, Copy, Database, Dna, FileCode2, FileText, Files, FlaskConical, Folder, FolderOpen, Grid2X2, Layers3, LayoutDashboard, LoaderCircle, Menu, Microscope, Moon, Network, Pencil, Plus, RefreshCw, Search, Settings2, ShieldCheck, SlidersHorizontal, Sparkles, Sun, Upload, Waypoints, X, XCircle, type LucideIcon } from "lucide-react";

import { MotionPreference, motionPreference } from "./workbench-effects";
import ProjectFileTable, { bytes, sources, formatLabels } from "./project-file-table";
import { FileLedger, IntakeQC } from "./file-workbench";
import DashboardTasks from "./dashboard-tasks";
import CommandPalette, { type CommandEntry } from "./command-palette";
import ToolCenter, { type ToolCard } from "./tool-center";
import { InputGuide } from "./quickstart-guide";
import { ScienceApiError, scienceApi as api, taskDestination, type RouteContext } from "./science-types";
import type { ProjectFile } from "./iteration-types";
import { APP_VERSION } from "./app-version";

function ModuleLoading() { return <div className="empty small" role="status"><LoaderCircle className="spin" aria-hidden="true" /><p>正在打开模块…</p></div>; }
const StructureWorkbench = dynamic(() => import("./structure-workbench"), { loading: ModuleLoading });
const TaskWorkbench = dynamic(() => import("./task-workbench"), { loading: ModuleLoading });
const SequenceWorkbench = dynamic(() => import("./sequence-workbench"), { loading: ModuleLoading });
const AlignmentWorkbench = dynamic(() => import("./alignment-workbench"), { loading: ModuleLoading });
const PreparationWorkbench = dynamic(() => import("./preparation-workbench"), { loading: ModuleLoading });
const FiguresWorkbench = dynamic(() => import("./figures-workbench"), { loading: ModuleLoading });
const SavedViewWorkspace = dynamic(() => import("./saved-view-workspace"), { loading: ModuleLoading });
const PdbImportDialog = dynamic(() => import("./pdb-import-dialog"), { loading: ModuleLoading });
const TaskReuseDialog = dynamic(() => import("./task-reuse-dialog"), { loading: ModuleLoading });
const FirstDistanceGuide = dynamic(() => import("./first-distance-guide"), { loading: ModuleLoading });

const WorkspaceHealth = dynamic(() => import("./workspace-health"), { loading: ModuleLoading });

const SCIENCE_READY = new Set(["explorer", "preparation", "sequence", "alignment", "visualization", "workflow", "figures"]);

type Project = { id: string; name: string; description: string; created_at: string };
type LabFile = ProjectFile;
type Capability = { id: string; name: string; status: string; description: string };
type UploadItem = { id: string; name: string; state: "queued" | "uploading" | "done" | "error"; message?: string };
type Module = { id: string; title: string; en: string; icon: LucideIcon; description: string; scope: string[]; group: string };
const MODULES: Module[] = [
  { id: "dashboard", title: "项目概况", en: "Dashboard", icon: LayoutDashboard, description: "查看项目文件、运行记录和研究入口。", scope: [], group: "工作空间" },
  { id: "tutorial", title: "1CRN 分步引导", en: "Guided measurement", icon: Microscope, description: "从公开结构选择真实原子，完成第一次测距。", scope: [], group: "工作空间" },
  { id: "explorer", title: "三维结构", en: "Structure Explorer", icon: Atom, description: "连接结构文件与生物学信息，查看链、残基、原子及结构元信息。", scope: ["PDB / mmCIF 结构解析", "链、残基与原子统计", "配体、金属和结构水识别"], group: "研究工具" },
  { id: "preparation", title: "结构准备", en: "Structure Preparation", icon: SlidersHorizontal, description: "筛选已有模型、完整链与组分，保留原始数据并生成可追溯的派生坐标。", scope: ["模型与完整链筛选", "组分类别与替代构象选择", "派生 mmCIF、修改清单与溯源"], group: "研究工具" },
  { id: "sequence", title: "序列分析", en: "Sequence Analysis", icon: Dna, description: "浏览序列文件、运行多序列比对并追溯原始位置。", scope: ["FASTA 序列信息", "MAFFT 多序列比对", "比对浏览与原始位置追溯"], group: "研究工具" },
  { id: "alignment", title: "结构比对", en: "Structure Alignment", icon: Layers3, description: "采用明确的原子选择和比对方法比较结构。", scope: ["双结构与链选择", "US-align 单链 Cα 比对", "RMSD、TM-score 与叠合视图"], group: "研究工具" },
  { id: "visualization", title: "三维结构", en: "Molecular Visualization", icon: Network, description: "交互式三维结构浏览，连接链、残基和空间位置。", scope: ["Mol* 本地结构加载", "链与残基选择", "Cartoon、Surface 与原子表示"], group: "研究工具" },
  { id: "figures", title: "科学绘图", en: "Scientific Figure Studio", icon: Sparkles, description: "保存真实结构 PNG、视图状态与来源记录，并恢复同源镜头和选择。", scope: ["原始与准备派生结构 PNG", "镜头、模型与原子选择恢复", "项目绘图历史与溯源下载"], group: "研究工具" },
  { id: "analysis", title: "结构分析", en: "Structural Analysis", icon: Activity, description: "在明确的方法和适用条件下，理解结构特征。", scope: ["基础结构质量检查", "接触图与溶剂可及面积", "相互作用与界面分析"], group: "研究工具" },
  { id: "literature", title: "文献研究", en: "Literature Research", icon: FileText, description: "检索可核查的研究证据，保存文献与结构的关联。", scope: ["PubMed / Europe PMC 检索", "DOI 与结构文献关联", "引用和研究记录"], group: "研究工具" },
  { id: "workflow", title: "分析任务", en: "Workflow Manager", icon: Waypoints, description: "统一保存工具参数、运行日志和分析结果。", scope: ["已注册工具与任务提交", "状态、日志和结果追踪", "可复现的运行记录"], group: "数据与管理" },
  { id: "files", title: "项目文件", en: "Project Files", icon: FolderOpen, description: "安全保存每一份原始数据，让研究有据可循。", scope: [], group: "工作空间" },
  { id: "tools", title: "工具中心", en: "Tool Center", icon: Grid2X2, description: "查看当前能力与后续模块，组织你的研究流程。", scope: [], group: "数据与管理" },
  { id: "settings", title: "设置", en: "Settings", icon: Settings2, description: "工作台外观、项目配置与本地存储信息。", scope: [], group: "数据与管理" },
];
const NAV = ["files", "dashboard", "explorer", "preparation", "sequence", "alignment", "figures", "workflow", "tools", "settings", "tutorial"];
const visibleModules = NAV.map(id => MODULES.find(item => item.id === id)!);
const accepted = ".pdb,.ent,.cif,.mmcif,.fasta,.fa,.faa,.fna";
// Project data lives on the server. A browser that denies preference storage can still run the workspace.
function readPreference(key: string) { try { return window.localStorage.getItem(key); } catch { return null; } }
function writePreference(key: string, value: string) { try { window.localStorage.setItem(key, value); } catch { /* Session state remains usable. */ } }

// The preview belongs to one visible record. A filter/selection change unmounts
// this component, cancels the read and cannot briefly relabel old text as another file.
function FilePreview({selected}: {selected: ProjectFile}) {
  const [preview, setPreview] = useState<{ text: string; truncated: boolean } | null>(null);
  const [previewError, setPreviewError] = useState("");
  const [previewLoading, setPreviewLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    void api<{ text: string; truncated: boolean }>(`/files/${selected.id}/preview`, { signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) setPreview(value); })
      .catch(error => { if (!controller.signal.aborted) setPreviewError(error.message); })
      .finally(() => { if (!controller.signal.aborted) setPreviewLoading(false); });
    return () => controller.abort();
  }, [selected.id]);
  return <section className="panel preview-panel"><div className="section-heading"><div><h2>文本预览</h2><p>{selected.name} <span>·</span> UTF-8 · 只读</p></div><span className="mini-badge">{preview?.truncated ? "前 16 KiB" : "原始文本"}</span></div>{previewLoading ? <div className="empty small"><LoaderCircle className="spin" /><p>读取预览…</p></div> : previewError ? <p className="inline-error">{previewError}</p> : <pre tabIndex={0} aria-label="原始文件文本预览">{preview?.text}</pre>}{preview?.truncated && <p className="preview-note">预览已截断。下载原始文件可查看全部内容。</p>}</section>;
}

export default function Workspace() {
  const [view, setView] = useState("files");
  const previousView = useRef(view);
  const moduleHeading = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => {
    if (previousView.current === view) return;
    previousView.current = view;
    window.scrollTo({ top: 0, behavior: "instant" });
    moduleHeading.current?.focus({ preventScroll: true });
  }, [view]);
  const [routeContext, setRouteContext] = useState<RouteContext>({});
  const routeRef = useRef(routeContext); routeRef.current = routeContext;
  const viewRef = useRef(view); viewRef.current = view;
  const [projectRefresh, setProjectRefresh] = useState(0);
  const initializeGeneration = useRef(0);
  const fileRefreshGeneration = useRef(0);
  const [theme, setTheme] = useState("light");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [narrowNav, setNarrowNav] = useState(false);
  const navToggle = useRef<HTMLButtonElement>(null);
  const navClose = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const query = window.matchMedia("(max-width: 800px)");
    const sync = () => { setNarrowNav(query.matches); if (!query.matches) setSidebarOpen(false); };
    sync(); query.addEventListener("change",sync);
    return () => query.removeEventListener("change",sync);
  }, []);
  useEffect(() => {
    if (sidebarOpen && narrowNav) navClose.current?.focus();
  }, [sidebarOpen,narrowNav]);
  function closeNav() {
    setSidebarOpen(false);
    requestAnimationFrame(() => navToggle.current?.focus());
  }
  const [commandOpen, setCommandOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [importBusy, setImportBusy] = useState(false);
  const importBusyRef = useRef(false);
  const featureReturnFocus = useRef<HTMLElement | null>(null);
  const commandReturnFocus = useRef<HTMLElement | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState("");
  const [files, setFiles] = useState<LabFile[]>([]);

  const [capabilities, setCapabilities] = useState<Capability[]>([]);
  const [buildId, setBuildId] = useState<string | null>(null);
  const [online, setOnline] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [search, setSearch] = useState("");
  const [format, setFormat] = useState("all");
  const [duplicatesOnly, setDuplicatesOnly] = useState(false);
  const [selected, setSelected] = useState<LabFile | null>(null);
  const [sourceType, setSourceType] = useState("unknown");
  const [uploading, setUploading] = useState(false);
  const [uploads, setUploads] = useState<UploadItem[]>([]);
  const [dragging, setDragging] = useState(false);
  const [projectModal, setProjectModal] = useState<"create" | "edit" | null>(null);
  const [projectName, setProjectName] = useState("");
  const [projectDescription, setProjectDescription] = useState("");
  const [saving, setSaving] = useState(false);
  const [projectError, setProjectError] = useState("");
  const [notice, setNotice] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const uploadPicker = useRef<HTMLButtonElement>(null);
  const activeProjectRef = useRef("");
  activeProjectRef.current = projectId;
  const uploadLock = useRef(false);
  const project = projects.find(p => p.id === projectId);
  const module = MODULES.find(m => m.id === view) || MODULES[0];
  const stats = useMemo(() => {
    const formats: Record<string, number> = { pdb:0, cif:0, fasta:0 };
    let total_bytes = 0;
    for (const file of files) {
      formats[file.format] = (formats[file.format] || 0) + 1;
      total_bytes += file.size;
    }
    return { file_count:files.length, total_bytes, formats };
  }, [files]);
  // Normalize once per file list, not once per keystroke. Duplicate membership
  // always refers to the entire selected project, independent of the active filter.
  const fileIndex = useMemo(() => {
    const counts = new Map<string, number>();
    const text = files.map(file => {
      counts.set(file.sha256, (counts.get(file.sha256) || 0) + 1);
      return [file.name, formatLabels[file.format], file.sha256].join(" ").toLowerCase();
    });
    let groups = 0, copies = 0;
    for (const count of counts.values()) if (count > 1) { groups++; copies += count; }
    return {counts, text, groups, copies};
  }, [files]);
  const currentFiles = useMemo(() => {
    const term = search.trim().toLowerCase();
    if (!term && format === "all" && !duplicatesOnly) return files;
    return files.filter((file, index) =>
      (format === "all" || file.format === format) &&
      (!duplicatesOnly || (fileIndex.counts.get(file.sha256) || 0) > 1) &&
      (!term || fileIndex.text[index].includes(term)));
  }, [files, fileIndex, format, search, duplicatesOnly]);
  // Keep the URL and selection for when the filter is cleared, but never show
  // actions for a file excluded by the visible results.
  const showFileDetails = !!selected && selected.project_id === projectId && currentFiles.some(file => file.id === selected.id);

  const navigate = useCallback((id: string, context?: RouteContext) => {
    if (!MODULES.some(item => item.id === id)) return;
    const next = context ?? { fileId: routeRef.current.fileId, ...(viewRef.current === id ? { taskId: routeRef.current.taskId, viewId: routeRef.current.viewId } : {}) };
    if (next.draftTaskId && !routeRef.current.draftTaskId) featureReturnFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const params = new URLSearchParams(); if (next.fileId) params.set("fileId", next.fileId); if (next.taskId) params.set("taskId", next.taskId); if (next.viewId) params.set("viewId", next.viewId); if (next.draftTaskId) params.set("draftTaskId", next.draftTaskId); if (next.sceneId) params.set("sceneId", next.sceneId); if (next.plateId) params.set("plateId", next.plateId);
    routeRef.current = next; viewRef.current = id; setRouteContext(next); setView(id); window.location.hash = id + (params.size ? `?${params}` : ""); setSidebarOpen(false);
  }, []);
  function changeProject(id: string) {
    if (uploadLock.current || importBusyRef.current || id === projectId) return;
    fileRefreshGeneration.current++; initializeGeneration.current++;
    activeProjectRef.current = id;
    setFiles([]); setSelected(null); setUploads([]); setSearch(""); setFormat("all"); setDuplicatesOnly(false); setLoading(true);
    navigate(view, {}); setProjectId(id); setCommandOpen(false); setImportOpen(false);
  }
  function openImport() { if (!projectId || uploadLock.current) return; featureReturnFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null; setImportOpen(true); }
  function openCommand() {
    commandReturnFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setCommandOpen(true);
  }
  const initialize = useCallback(async () => {
    const generation = ++initializeGeneration.current;
    const fileGeneration = ++fileRefreshGeneration.current;
    const current = () => generation === initializeGeneration.current && fileGeneration === fileRefreshGeneration.current;
    // Only bootstrap reads may replay. Mutation requests and manual reconnect keep their own contracts.
    async function readStartup<T>(path: "/projects" | "/health" | "/capabilities"): Promise<T> {
      try { return await api<T>(path); }
      catch (error) {
        const transient = error instanceof TypeError || error instanceof ScienceApiError && [500, 502, 503, 504].includes(error.status);
        if (!transient || !current()) throw error;
        await new Promise<void>(resolve => window.setTimeout(resolve, 220));
        if (!current()) throw error;
        return api<T>(path);
      }
    }
    setLoading(true); setLoadError("");
    try {
      const [ps, health, caps] = await Promise.all([readStartup<Project[]>("/projects"), readStartup<{ status: string; build_id?: string | null }>("/health"), readStartup<Capability[]>("/capabilities")]);
      if (!current()) return;
      setProjects(ps); setOnline(!!health.status); setBuildId(health.build_id || null); setCapabilities(caps);
      const saved = activeProjectRef.current || readPreference("structuralab.project");
      setProjectId(ps.find(p => p.id === saved)?.id || ps[0]?.id || "");
      setProjectRefresh(value => value + 1);
    } catch (e) { if (current()) { setLoadError(e instanceof Error ? e.message : "无法连接本地服务"); setOnline(false); } }
    finally { if (current()) setLoading(false); }
  }, []);

  useEffect(() => {
    document.documentElement.dataset.motion = motionPreference(readPreference("structuralab.motion"));
    const savedTheme = readPreference("structuralab.theme") === "dark" ? "dark" : "light";
    setTheme(savedTheme); document.documentElement.dataset.theme = savedTheme;
    const readHash = () => {
      const [hash, query = ""] = window.location.hash.slice(1).split("?");
      const target = hash === "upload" ? "files" : hash || "files";
      if (!MODULES.some(m => m.id === target)) return;
      const params = new URLSearchParams(query);
      const context: RouteContext = hash === "upload" ? { focusUpload: true } : {
        fileId: params.get("fileId") || undefined, taskId: params.get("taskId") || undefined,
        viewId: params.get("viewId") || undefined, sceneId: params.get("sceneId") || undefined, plateId: params.get("plateId") || undefined, draftTaskId: params.get("draftTaskId") || undefined,
      };
      routeRef.current = context; viewRef.current = target; setView(target); setRouteContext(context);
    };
    readHash(); window.addEventListener("hashchange", readHash); void initialize();
    return () => { initializeGeneration.current++; window.removeEventListener("hashchange", readHash); };
  }, [initialize]);

  const refreshProject = useCallback(async (id: string) => {
    if (!id) return;
    const generation = ++fileRefreshGeneration.current;
    const current = () => activeProjectRef.current === id && generation === fileRefreshGeneration.current;
    setLoading(true); setLoadError("");
    try {
      const fs = await api<LabFile[]>(`/files?project_id=${id}`);
      if (!current()) return false;
      setFiles(fs); setOnline(true); setLoadError(""); return true;
    } catch (reason) {
      if (!current()) return false;
      setLoadError(reason instanceof Error ? reason.message : "刷新失败"); setOnline(false); throw reason;
    } finally { if (current()) setLoading(false); }
  }, []);

  useEffect(() => {
    activeProjectRef.current = projectId;
    setSelected(null); setFiles([]); setSearch(""); setFormat("all"); setDuplicatesOnly(false);
    if (!projectId) return;
    writePreference("structuralab.project", projectId);
    setLoading(true); setLoadError("");
    void refreshProject(projectId).catch(() => undefined);
  }, [projectId, refreshProject, projectRefresh]);

  useEffect(() => { if (view === "files" && routeContext.fileId) setSelected(files.find(file => file.id === routeContext.fileId) || null); }, [files, routeContext.fileId, view]);
  useEffect(() => {
    if (view === "files" && projectId && online && routeContext.focusUpload) uploadPicker.current?.focus();
  }, [view, projectId, online, routeContext.focusUpload]);


  useEffect(() => { if (notice) { const timer = setTimeout(() => setNotice(""), 4500); return () => clearTimeout(timer); } }, [notice]);
  useEffect(() => { const esc = (event: KeyboardEvent) => { if (event.key === "Escape") { if (!saving) setProjectModal(null); setSidebarOpen(false); } }; window.addEventListener("keydown", esc); return () => window.removeEventListener("keydown", esc); }, [saving]);
  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if (sidebarOpen || event.defaultPrevented || event.isComposing || event.keyCode === 229 || projectModal || importOpen || routeContext.draftTaskId) return;
      if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (commandOpen) setCommandOpen(false); else openCommand();
      }
    };
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [sidebarOpen, projectModal, commandOpen, importOpen, routeContext.draftTaskId]);

  function toggleTheme() { const next = theme === "light" ? "dark" : "light"; setTheme(next); document.documentElement.dataset.theme = next; writePreference("structuralab.theme", next); }
  function openProject(mode: "create" | "edit") { setProjectModal(mode); setProjectName(mode === "edit" ? project?.name || "" : ""); setProjectDescription(mode === "edit" ? project?.description || "" : ""); setProjectError(""); }
  async function saveProject(event: FormEvent) {
    event.preventDefault(); if (!projectName.trim()) return; setSaving(true); setProjectError("");
    try {
      const saved = await api<Project>(projectModal === "edit" ? `/projects/${projectId}` : "/projects", { method: projectModal === "edit" ? "PATCH" : "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: projectName.trim(), description: projectDescription.trim() }) });
      setProjects(previous => projectModal === "edit" ? previous.map(p => p.id === saved.id ? saved : p) : [saved, ...previous]); changeProject(saved.id); setProjectModal(null); setNotice("项目已保存");
    } catch (e) { setProjectError(e instanceof Error ? e.message : "保存失败"); } finally { setSaving(false); }
  }
  async function uploadFiles(chosen: FileList | File[]) {
    if (uploadLock.current || importBusyRef.current || !projectId || !chosen.length) return;
    uploadLock.current = true; setSearch(""); setFormat("all"); setDuplicatesOnly(false); setUploading(true); setDragging(false); setSelected(null); navigate("files", {});
    const batch = Array.from(chosen).map(file => ({ file, id: crypto.randomUUID() }));
    setUploads(batch.map(({ file, id }) => ({ id, name: file.name, state: "queued" })));
    let last: LabFile | null = null;
    for (const item of batch) {
      setUploads(previous => previous.map(row => row.id === item.id ? { ...row, state: "uploading" } : row));
      const body = new FormData(); body.append("file", item.file); body.append("project_id", projectId); body.append("source_type", sourceType);
      try {
        const saved = await api<LabFile>("/files", { method: "POST", body });
        last = saved;
        setUploads(previous => previous.map(row => row.id === item.id ? { ...row, state: "done", message: "已校验并保存" } : row));
      }
      catch (e) { setUploads(previous => previous.map(row => row.id === item.id ? { ...row, state: "error", message: e instanceof Error ? e.message : "上传失败" } : row)); }
    }
    try { await refreshProject(projectId); if (last && activeProjectRef.current === projectId) { setSelected(last); if (viewRef.current === "files") navigate("files", { fileId: last.id }); } }
    catch { /* refreshProject owns scoped connection errors. */ }
    setUploading(false); uploadLock.current = false; if (inputRef.current) inputRef.current.value = "";
  }

  const fileTable = (compact = false, toolbar?: React.ReactNode, toolbarEnd?: React.ReactNode) => <ProjectFileTable toolbar={toolbar} toolbarEnd={toolbarEnd}
    key={projectId} filterKey={JSON.stringify([format,search,duplicatesOnly,routeContext.fileId])} hashCounts={fileIndex.counts}
    open={file => navigate(file.format === "fasta" ? "sequence" : "visualization", { fileId:file.id })}
    files={compact ? files : currentFiles} hasFiles={!!files.length} loading={loading} compact={compact}
    selectedId={selected?.id} canAdd={!!projectId && !uploading && online} add={chooseLocalFile}
    select={file => { setSelected(file); navigate("files", { fileId:file.id }); }} />;

  const commandEntries: CommandEntry[] = commandOpen ? [
    ...visibleModules.map(item => ({ id: `module:${item.id}`, kind: "module" as const, title: item.title, detail: item.en + (item.scope.length && !SCIENCE_READY.has(item.id) ? " · 后续开发" : ""), keywords: item.scope.join(" "), icon: item.icon, onSelect: () => navigate(item.id) })),
    ...files.filter(file => file.project_id === projectId).map(file => ({ id: `file:${file.id}`, kind: "file" as const, title: file.name, detail: `${formatLabels[file.format] || file.format} · v${file.version} · ${bytes(file.size)}`, keywords: file.sha256, onSelect: () => { setSearch(""); setFormat("all"); setDuplicatesOnly(false); navigate("files", { fileId: file.id }); } })),
    ...projects.map(item => ({ id: `project:${item.id}`, kind: "project" as const, title: item.name, detail: item.id === projectId ? "当前项目" : uploading ? "上传期间暂不可切换" : item.description || "切换到此项目的独立工作空间", keywords: item.description, disabled: uploading, onSelect: () => { if (item.id !== projectId) changeProject(item.id); } })),
  ] : [];
  const toolCards: ToolCard[] = view !== "tools" ? [] : [MODULES.find(item => item.id === "files")!, ...MODULES.filter(item => item.scope.length)].map(item => {
    const implemented = item.id === "files" || SCIENCE_READY.has(item.id);
    const runtimeId = item.id === "sequence" ? "msa" : ["alignment", "preparation"].includes(item.id) ? item.id : undefined;
    const runtimeReady = !runtimeId || capabilities.some(capability => capability.id === runtimeId && capability.status === "available");
    return { ...item, keywords: item.scope.join(" "), status: !implemented ? "planned" : !online || !runtimeReady ? "limited" : "available", statusLabel: !implemented ? "后续开发" : !online ? "等待本地服务" : !runtimeReady ? item.id === "sequence" ? "基础可用 · MAFFT 待就绪" : "运行环境待就绪" : runtimeId ? "本地工具可用" : "已就绪" };
  });

  function chooseLocalFile() {
    inputRef.current?.click();
  }
  const guideFiles = view === "files" ? currentFiles : files;
  const guideFile = (view === "files" && showFileDetails && selected) || guideFiles.find(file => file.format !== "fasta") || guideFiles[0];
  const inputGuide = <InputGuide file={guideFile} ready={!!projectId && !loading && !uploading && !importBusy && online}
    onUpload={chooseLocalFile} onImport={openImport} navigate={navigate} />;

  return <div className="app-shell">
    <a className="skip-workspace" href="#workspace-main" onClick={event => { event.preventDefault(); document.getElementById("workspace-main")?.focus(); }}>跳到工作区</a>
    {sidebarOpen && <button className="sidebar-backdrop" aria-label="关闭导航" tabIndex={-1} onClick={closeNav} />}
    <aside id="workspace-navigation" className={sidebarOpen ? "sidebar open" : "sidebar"}
      inert={(narrowNav && !sidebarOpen) || commandOpen || importOpen || !!routeContext.draftTaskId || undefined}
      onKeyDown={event => { if (event.key === "Escape" && sidebarOpen) { event.preventDefault(); closeNav(); } }}>
      <div className="brand-row"><a className="brand" href="#files" onClick={() => navigate("files", {})}>StructuraLab</a>
        <button type="button" className="icon-button nav-close" ref={navClose} aria-label="关闭工作区侧栏" onClick={closeNav}><X size={18} aria-hidden="true" /></button>
      </div>
      <div className="sidebar-project"><label htmlFor="active-project">项目</label>
        <div className="project-select"><select id="active-project" aria-label="当前项目" value={projectId} onChange={e => changeProject(e.target.value)} disabled={uploading || importBusy || !projects.length}>{projects.length ? projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>) : <option value="">等待本地服务</option>}</select><ChevronDown size={13} aria-hidden="true" /></div>
        <button className="new-project" onClick={() => openProject("create")} disabled={!online || uploading}><Plus size={13} aria-hidden="true" />新建项目</button>
      </div>
      <nav aria-label="主导航">{["工作空间","研究工具","数据与管理"].map(group => <div className="nav-group" key={group}>
        <div className="nav-label">{group}</div>
        {visibleModules.filter(item => item.group === group).map(m => {
          const current = view === m.id || (view === "visualization" && m.id === "explorer");
          return <button key={m.id} onClick={() => navigate(m.id)} className={current ? "nav-item active" : "nav-item"} aria-current={current ? "page" : undefined}>
            <m.icon size={15} strokeWidth={1.65} aria-hidden="true" /><span>{m.title}</span>
          </button>;
        })}
      </div>)}</nav>
      <div className="sidebar-foot"><span className="online-dot" data-online={online} aria-hidden="true" /><span>本机 · {online ? "已连接" : "等待连接"}</span><small>{buildId ?? APP_VERSION}</small></div>
    </aside>

    <div className="main-shell" inert={(narrowNav && sidebarOpen) || commandOpen || importOpen || !!routeContext.draftTaskId || undefined}><header className="topbar">
      <div className="breadcrumb"><button className="icon-button mobile-menu" ref={navToggle} aria-expanded={sidebarOpen} aria-controls="workspace-navigation" aria-label="打开导航" onClick={() => setSidebarOpen(true)}><Menu size={19} aria-hidden="true" /></button>
        <span className="breadcrumb-project" title={project?.name}>{project?.name || "本机工作区"}</span>
      </div>
      <div className="topbar-actions"><button className="command-trigger" aria-label="打开全局搜索" aria-keyshortcuts="Control+K Meta+K" onClick={openCommand}><Search size={16} aria-hidden="true" /><span>搜索</span><kbd>Ctrl K</kbd></button>
        <button className="icon-button theme-toggle" onClick={toggleTheme} title={theme === "light" ? "切换深色主题" : "切换浅色主题"} aria-label={theme === "light" ? "切换深色主题" : "切换浅色主题"}>{theme === "light" ? <Moon size={17} aria-hidden="true" /> : <Sun size={17} aria-hidden="true" />}</button>
      </div>
    </header>
      <main id="workspace-main" tabIndex={-1}>
        <input ref={inputRef} type="file" id="upload-input" data-testid="upload-input" hidden aria-label="选择项目文件" accept={accepted} multiple onChange={e => { if (e.target.files) void uploadFiles(e.target.files); }} />
        {loadError && <div className="error-banner" role="alert"><XCircle size={18} /><div><strong>本地服务连接异常</strong><p>{loadError}。请确认 API 已启动。</p></div><button className="button small-button" onClick={() => void initialize()}>重新连接</button></div>}
        <div className="page-heading" key={view}><h1 ref={moduleHeading} tabIndex={-1}>{module.title}</h1>
          {["dashboard","explorer","visualization"].includes(view) && <div className="heading-actions">
            <button className="button primary" onClick={chooseLocalFile} disabled={!projectId || uploading || !online}><Upload size={15} aria-hidden="true" />{uploading ? "正在上传…" : "上传文件"}</button>
          </div>}
        </div>
        {view === "dashboard" && <>
          <div className="overview-strip" aria-label="当前项目统计"><span>原始文件 <b>{loading ? "—" : stats.file_count}</b></span>
            <span>结构 <b>{(stats.formats.pdb || 0) + (stats.formats.cif || 0)}</b></span><span>序列文件 <b>{stats.formats.fasta || 0}</b></span>
            <span>占用 <b>{bytes(stats.total_bytes)}</b></span><button type="button" className="text-button" onClick={() => openProject("edit")} disabled={!project}>编辑项目</button></div>
          <div className="recent-work"><section className="panel recent-files">
            <div className="section-heading"><h2>最近文件</h2><button className="text-button" onClick={() => navigate("files")}>全部文件<ArrowRight size={14} aria-hidden="true" /></button></div>{fileTable(true)}</section>
            <DashboardTasks key={projectId} projectId={projectId} files={files} navigate={navigate} /></div>
          {inputGuide}
        </>}

        {view === "files" && <>
          <section className={dragging ? "file-intake dragging" : "file-intake"}
            onDragOver={event => { event.preventDefault(); if (!uploading) setDragging(true); }}
            onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setDragging(false); }}
            onDrop={event => { event.preventDefault(); setDragging(false); void uploadFiles(event.dataTransfer.files); }}
            aria-label="文件上传区域">
            <div className="file-intake-actions">
              <button className="button primary" ref={uploadPicker} onClick={chooseLocalFile} aria-describedby="upload-instructions" disabled={uploading || !projectId || !online}>选择本地文件</button>
              <button className="button" onClick={openImport} disabled={!projectId || uploading || !online}>从 PDB 导入</button>
              <label>来源<select aria-label="数据来源" value={sourceType} onChange={e => setSourceType(e.target.value)} disabled={uploading || !projectId}>{Object.entries(sources).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
            </div>
            <p id="upload-instructions">也可拖入 PDB、mmCIF、FASTA。默认每份 ≤ 25 MiB；同名文件保留各版本。来源由你声明。</p>
          </section>
          {uploads.length > 0 && <div className="file-upload-feedback" data-testid="upload-feedback" data-failed={uploads.some(item => item.state === "error")}>
            <span role="status" aria-atomic="true">{uploading ? "正在校验 · " : ""}已保存 {uploads.filter(item => item.state === "done").length} / {uploads.length}{uploads.some(item => item.state === "error") && " · " + uploads.filter(item => item.state === "error").length + " 个失败"}</span>
            {!uploading && <button type="button" className="text-button" onClick={() => setUploads([])}>清除提示</button>}
            {uploads.some(item => item.state === "error") && <ul aria-label="未保存的文件">{uploads.filter(item => item.state === "error").map(item => <li key={item.id}><strong>{item.name}</strong>：{item.message || "上传失败"}。修正后可重新选择该文件。</li>)}</ul>}
            {uploads.some(item => item.state !== "error") && <details><summary>上传明细</summary><ul>{uploads.filter(item => item.state !== "error").map(item => <li key={item.id}>{item.name} · {item.message || (item.state === "uploading" ? "进行中" : "排队中")}</li>)}</ul></details>}
          </div>}
          <div className={showFileDetails ? "files-workspace has-detail" : "files-workspace"}><section className="panel files-panel" aria-label="项目文件列表">
            {fileTable(false,<div className="inline-file-filters">
              <label className="file-local-search"><Search size={15} aria-hidden="true" /><input aria-label="搜索项目文件" placeholder="名称、格式或 SHA-256" value={search} onChange={event => setSearch(event.target.value)} />{search && <button type="button" className="icon-button" aria-label="清空文件搜索" onClick={() => setSearch("")}><X size={14} aria-hidden="true" /></button>}</label>
              <div className="format-filters" role="group" aria-label="文件格式筛选">{[["all", "全部"],["pdb", "PDB"],["cif", "mmCIF"],["fasta", "FASTA"]].map(([value,label]) => <button type="button" className={format === value ? "selected" : ""} aria-pressed={format === value} key={value} onClick={() => setFormat(value)}>{label}</button>)}</div>
              {(fileIndex.groups > 0 || duplicatesOnly) && <button type="button" className="text-button same-filter" aria-pressed={duplicatesOnly} title={fileIndex.groups + " 组同内容，原件及版本都保留"} onClick={() => setDuplicatesOnly(v => !v)}>{duplicatesOnly ? "取消同内容筛选" : "只看相同内容"}</button>}
            </div>,<div className="files-table-end"><span role="status">{currentFiles.length} / {files.length} 项 · {bytes(stats.total_bytes)}</span><button type="button" className="icon-button" title="刷新文件列表" aria-label="刷新文件列表" disabled={uploading || !projectId} onClick={() => { void refreshProject(projectId).catch(() => undefined); }}><RefreshCw size={15} aria-hidden="true" /></button></div>)}
          </section>
          {showFileDetails && selected && <div className="file-inspector-col"><aside className="panel detail-panel" aria-label="文件详情"><div className="section-heading"><h2>文件详情</h2><button className="icon-button" aria-label="关闭文件详情" onClick={() => { setSelected(null); navigate("files", {}); }}><X size={17} /></button></div><div className="detail-file"><h3>{selected.name}</h3><span className={`format-tag ${selected.format}`}>{formatLabels[selected.format]}</span><span className="version-tag">版本 {selected.version}</span></div><dl className="metadata"><div><dt>所属项目</dt><dd>{project?.name}</dd></div><div><dt>文件大小</dt><dd>{bytes(selected.size)}<small>{selected.size.toLocaleString()} bytes</small></dd></div><div><dt>上传时间</dt><dd>{new Date(selected.created_at).toLocaleString("zh-CN", { hour12: false })}</dd></div><div><dt>来源声明</dt><dd>{sources[selected.source_type] || "未声明"}</dd></div></dl><div className="hash-block"><div><span>SHA-256</span><button className="icon-button" title="复制 SHA-256" aria-label="复制 SHA-256" onClick={() => { void navigator.clipboard.writeText(selected.sha256).then(() => setNotice("SHA-256 已复制")).catch(() => setNotice("无法访问剪贴板，请手动复制")); }}><Copy size={13} /></button></div><code>{selected.sha256}</code>{(fileIndex.counts.get(selected.sha256) || 0) > 1 &&
            <button type="button" className="text-button" onClick={() => {setSearch(selected.sha256); setFormat("all"); setDuplicatesOnly(false);}}>查看相同内容的所有版本</button>}</div>{selected.import_source && <div className="file-import-source" data-testid="file-import-source"><h4>RCSB PDB 导入来源</h4><p>{selected.import_source.entry_id} · {selected.import_source.canonical_id}</p><p>获取时间：{new Date(selected.import_source.retrieved_at).toLocaleString("zh-CN")}</p><a href={selected.import_source.url} target="_blank" rel="noopener noreferrer">{selected.import_source.url}</a><small>实际下载 {selected.import_source.size.toLocaleString()} bytes；源校验值</small><code>{selected.import_source.sha256}</code></div>}<div className="validation-block"><h4><ShieldCheck size={16} />格式校验通过</h4>{selected.validation.checks.map((check, index) => <p key={index}><Check size={12} />{check}</p>)}{selected.validation.warnings.map((warning, index) => <div className="validation-warning" key={index}>{warning}</div>)}<small>基础格式校验不等于结构质量验证。可在结构浏览器进一步查看解析报告。</small></div><a className="button primary full-width" href={`/api/files/${selected.id}/download`}><ArrowDownToLine size={16} />下载原始文件</a><div className="file-open-actions"><button className="button full-width" onClick={() => navigate(selected.format === "fasta" ? "sequence" : "explorer", { fileId: selected.id })}>{selected.format === "fasta" ? "打开序列分析" : "打开结构浏览器"}<ArrowRight size={14} /></button>{selected.format !== "fasta" && <button className="text-button" onClick={() => navigate("alignment", { fileId: selected.id })}>用于双结构比对<Layers3 size={14} /></button>}{selected.format !== "fasta" && <button className="text-button" onClick={() => navigate("preparation", { fileId: selected.id })}>用于结构准备<SlidersHorizontal size={14} /></button>}</div></aside><FileLedger file={selected} navigate={navigate} /><FilePreview key={selected.id} selected={selected} /></div>}
          </div>
          <IntakeQC key={projectId} projectId={projectId} files={files} />
        </>}

        {view === "tools" && <ToolCenter tools={toolCards} navigate={navigate} />}
        {view === "tutorial" && (projectId ? <FirstDistanceGuide key={projectId} projectId={projectId} projectName={project?.name || projectId} navigate={navigate} onSaved={sample => {
          if (activeProjectRef.current !== sample.project_id) return;
          setFiles(previous => previous.some(item => item.id === sample.id) ? previous : [sample, ...previous]);
          void refreshProject(sample.project_id).catch(() => undefined);
        }} /> : <div className="empty small" role="status">正在连接项目…</div>)}

        {module.scope.length > 0 && !SCIENCE_READY.has(view) && <p className="inline-unavailable">此模块尚未提供。可回到 <button type="button" className="text-button" onClick={() => navigate("files",{})}>项目文件</button>。</p>}

        {["explorer", "visualization", "preparation"].includes(view) && routeContext.viewId && <SavedViewWorkspace key={`${projectId}:${view}`} projectId={projectId} viewId={routeContext.viewId} mode={view} context={routeContext} files={files} navigate={navigate} />}
        {["explorer", "visualization"].includes(view) && !routeContext.viewId && <StructureWorkbench key={projectId} projectId={projectId} initialFileId={routeContext.fileId} files={files} mode={view as "explorer" | "visualization"} navigate={navigate} taskId={routeContext.taskId} onImport={openImport} onUpload={chooseLocalFile} />}
        {view === "figures" && <FiguresWorkbench key={projectId} projectId={projectId} viewId={routeContext.viewId} plateId={routeContext.plateId} navigate={navigate} />}
        {view === "preparation" && !routeContext.viewId && <PreparationWorkbench key={projectId} files={files} projectId={projectId} navigate={navigate} taskId={routeContext.taskId} initialFileId={routeContext.fileId} />}
        {view === "alignment" && <AlignmentWorkbench key={projectId} files={files} projectId={projectId} navigate={navigate} sceneId={routeContext.sceneId} taskId={routeContext.taskId} initialFileId={routeContext.fileId} />}
        {view === "workflow" && <TaskWorkbench key={projectId} files={files} projectId={projectId} navigate={navigate} taskId={routeContext.taskId} initialFileId={routeContext.fileId} />}
        {view === "sequence" && <SequenceWorkbench key={projectId} files={files} projectId={projectId} navigate={navigate} initialFileId={routeContext.fileId} taskId={routeContext.taskId} />}

        {view === "settings" && <div className="settings-grid"><WorkspaceHealth key={projectId} projectId={projectId} online={online} /><section className="panel settings-card"><div className="section-heading"><h2>工作台外观</h2><Sun size={18} /></div><p>选择适合研究环境的显示主题，设置会保存在此浏览器。</p><div className="theme-options">{["light", "dark"].map(value => <button key={value} className={`theme-option ${theme === value ? "selected" : ""}`} onClick={() => { setTheme(value); document.documentElement.dataset.theme = value; writePreference("structuralab.theme", value); }}><span className={`theme-preview ${value}`}><i /><b /><b /></span><span>{value === "light" ? "浅色主题" : "深色主题"}{theme === value && <CheckCircle2 size={15} />}</span></button>)}</div><MotionPreference /><div className="setting-info"><span>界面语言</span><strong>简体中文 · English module names</strong></div></section><section className="panel settings-card"><div className="section-heading"><h2>当前项目</h2><FolderOpen size={18} /></div><h3>{project?.name || "尚未连接"}</h3><p>{project?.description || "可添加项目说明，记录研究目的与数据范围。"}</p><button className="button" onClick={() => openProject("edit")} disabled={!project}><Pencil size={15} />编辑项目信息</button><div className="setting-info"><span>项目 ID</span><code>{projectId || "—"}</code></div></section><section className="panel settings-card"><div className="section-heading"><h2>本地存储</h2><Database size={18} /></div><div className="storage-status"><span className="online-dot" data-online={online} /><strong>{online ? "本地 API 已连接" : "本地 API 未连接"}</strong></div><p>文件保存在本地数据目录，项目与文件信息通过 SQLite 持久化。关闭浏览器不会删除数据。</p><div className="setting-info"><span>当前项目文件</span><strong>{stats.file_count} 份 · {bytes(stats.total_bytes)}</strong></div><div className="setting-info"><span>存储方式</span><strong>原始文件 + SQLite 元数据</strong></div><p className="settings-note">全部项目可在停机后备份。展开“如何备份和恢复全部项目？”查看步骤。</p></section><section className="panel settings-card"><div className="section-heading"><h2>关于 StructuraLab</h2><FlaskConical size={18} /></div><span className="version-label">{buildId || APP_VERSION} <small>{buildId ? "本地桌面版" : "Research"}</small></span><p>Structural Biology Research Platform</p><p>反馈与建议 · <a className="lab-feedback" href="https://github.com/luohao000526-glitch/StructuraLab/issues" target="_blank" rel="noopener noreferrer">GitHub Issues</a></p><div className="setting-info"><span>当前交付</span><strong>第 1–7 项 · 本地科研工作台</strong></div><div className="setting-info"><span>已注册能力</span><strong>{capabilities.filter(c => c.status === "available").length} 项可用</strong></div></section></div>}

      </main>
    </div>
    {importOpen && projectId && <PdbImportDialog key={projectId} projectId={projectId} projectName={project?.name || projectId} returnFocus={featureReturnFocus.current} onClose={() => setImportOpen(false)} onBusy={busy => { importBusyRef.current = busy; setImportBusy(busy); }} onSaved={file => { if (activeProjectRef.current !== file.project_id) return; setFiles(previous => previous.some(item => item.id === file.id) ? previous : [file, ...previous]); void refreshProject(file.project_id).catch(() => undefined); }} onImported={async (file, target) => { const refreshed = await refreshProject(file.project_id); if (!refreshed || activeProjectRef.current !== file.project_id) return; setSelected(file); setImportOpen(false); navigate(target, { fileId: file.id }); }} />}
    {routeContext.draftTaskId && projectId && <TaskReuseDialog key={`${projectId}:${routeContext.draftTaskId}`} projectId={projectId} sourceTaskId={routeContext.draftTaskId} returnFocus={featureReturnFocus.current} onClose={() => navigate(view, { fileId: routeContext.fileId, taskId: routeContext.taskId, viewId: routeContext.viewId })} onCreated={task => { if (activeProjectRef.current !== task.project_id) return; window.dispatchEvent(new CustomEvent("structuralab:task-created", { detail: { projectId: task.project_id, toolId: task.tool_id } })); navigate(taskDestination(task.tool_id), { taskId: task.id, fileId: task.file_id }); setNotice("已根据历史草稿创建新任务，原记录保持不变"); }} />}
    {commandOpen && <CommandPalette entries={commandEntries} projectName={project?.name || ""} filesLoading={loading} returnFocus={commandReturnFocus.current} onClose={() => setCommandOpen(false)} />}
    {notice && <div className="toast" role="status"><CheckCircle2 size={17} />{notice}<button className="icon-button" aria-label="关闭通知" onClick={() => setNotice("")}><X size={14} /></button></div>}
    {projectModal && <div className="modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget && !saving) setProjectModal(null); }}><section className="modal" role="dialog" aria-modal="true" aria-labelledby="project-dialog-title"><div className="modal-heading"><span className="project-emblem"><FolderOpen size={23} /></span><button className="icon-button" aria-label="关闭项目对话框" onClick={() => setProjectModal(null)} disabled={saving}><X size={19} /></button></div><h2 id="project-dialog-title">{projectModal === "create" ? "创建研究项目" : "编辑研究项目"}</h2><p>为相关结构与序列建立独立的数据空间。</p><form onSubmit={saveProject}><label>项目名称<input autoFocus required maxLength={100} placeholder="例如：蛋白结构研究" value={projectName} onChange={e => setProjectName(e.target.value)} /></label><label>项目说明 <span>选填</span><textarea rows={3} maxLength={2000} placeholder="记录研究目的、数据来源或备注…" value={projectDescription} onChange={e => setProjectDescription(e.target.value)} /></label>{projectError && <div className="inline-error" role="alert">{projectError}</div>}<div className="modal-actions"><button type="button" className="button" onClick={() => setProjectModal(null)} disabled={saving}>取消</button><button type="submit" className="button primary" disabled={saving || !projectName.trim()}>{saving && <LoaderCircle size={15} className="spin" />}{saving ? "正在保存…" : "保存项目"}</button></div></form></section></div>}
  </div>;
}

