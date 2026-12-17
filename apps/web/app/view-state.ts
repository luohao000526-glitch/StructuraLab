import type { StructureReport } from "./science-types";

export const VIEW_SCHEMA = "1" as const;
// Snapshot compatibility and installer version are independent. The 1.1 preview
// does not change the persisted 1.0 viewer contract or rewrite historical states.
export const VIEW_APP = "1.0.0" as const;
export const COMPATIBLE_VIEW_APPS = ["0.6.0", "0.7.0", VIEW_APP] as const;
export const MOLSTAR_VERSION = "5.13.1" as const;
export type ViewSource = { kind: "original" | "prepared"; project_id: string; file_id: string; result_id: string | null; task_id: string | null; sha256: string; original_sha256: string; format: "pdb" | "cif"; name: string };
export type ViewDisplay = { representation: "cartoon" | "molecular-surface" | "ball-and-stick" | "spacefill"; color: "chain-id" | "element-symbol" | "residue-name"; waters: boolean; background: "#f3f6fa" | "#ffffff" | "#0b1220"; polymer_fallback: boolean };
export type ViewCamera = { mode: "perspective" | "orthographic"; fov: number; position: [number, number, number]; up: [number, number, number]; target: [number, number, number]; radius: number; radiusMax: number; fog: number; clipFar: boolean; minNear: number; minFar: number };
export type ViewState = {
  schema_version: typeof VIEW_SCHEMA; app_version: typeof COMPATIBLE_VIEW_APPS[number]; molstar_version: typeof MOLSTAR_VERSION; capture_id: string; created_at: string;
  source: ViewSource; model: { id: string; index: number; atom_count: number }; display: ViewDisplay;
  selection: { index_semantics: "molstar-5.13.1-atomic-unit-order"; atom_indices: number[]; count: number; chain_key: string | null; residue_key: string | null };
  camera: ViewCamera; image: { width: number; height: number; transparent: boolean; mime_type: "image/png"; sha256: string };
};
export type CaptureOptions = { width: number; height: number; transparent: boolean };
export type ViewCapture = { state: ViewState; png: Blob };
export type ViewRestore = { nonce: string; state: ViewState };
export type ViewArtifact = { name: "view.png" | "view-state.json" | "provenance.json"; size: number; sha256: string; media_type: string };
export type SavedView = { id: string; project_id: string; title: string; created_at: string; source_kind: ViewSource["kind"]; source_file_id: string; source_result_id: string | null; capture_id: string; state: ViewState; artifacts: ViewArtifact[] };
export type ViewSummary = Omit<SavedView, "state"> & { source_name: string; model_id: string; width: number; height: number };
export const defaultViewDisplay = (waters = false): ViewDisplay => ({ representation: "cartoon", color: "chain-id", waters, background: "#f3f6fa", polymer_fallback: false });
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const sha = /^[0-9a-f]{64}$/;
function check(condition: unknown, message: string): asserts condition { if (!condition) throw new Error(message); }
function object(value: unknown, keys: string[], label: string): Record<string, unknown> {
  check(value && typeof value === "object" && !Array.isArray(value), `${label}必须是对象。`);
  const result = value as Record<string, unknown>;
  check(Object.keys(result).length === keys.length && keys.every(key => Object.hasOwn(result, key)), `${label}字段不完整或包含未知字段。`);
  return result;
}
function number(value: unknown, label: string, minimum = 0, integer = false) { check(typeof value === "number" && Number.isFinite(value) && value >= minimum && (!integer || Number.isInteger(value)), `${label}数值无效。`); return value; }
function text(value: unknown, label: string) { check(typeof value === "string" && value.length > 0 && value.length <= 4096, `${label}必须是有效文本。`); return value; }
function bool(value: unknown, label: string) { check(typeof value === "boolean", `${label}必须是布尔值。`); }
export function validateCaptureOptions(options: CaptureOptions) {
  for (const [key, value] of Object.entries({ width: options.width, height: options.height })) { number(value, key, 256, true); check(value <= 4096, "图像每边必须为 256–4096 像素。"); }
  check(options.width * options.height <= 8_388_608, "图像总像素不能超过 8,388,608。"); bool(options.transparent, "透明背景");
}
export function parseViewState(value: unknown): ViewState {
  const root = object(value, ["schema_version", "app_version", "molstar_version", "capture_id", "created_at", "source", "model", "display", "selection", "camera", "image"], "视图状态");
  check(root.schema_version === VIEW_SCHEMA && COMPATIBLE_VIEW_APPS.some(version => version === root.app_version) && root.molstar_version === MOLSTAR_VERSION, `不支持此视图版本；需要 schema ${VIEW_SCHEMA}、StructuraLab ${COMPATIBLE_VIEW_APPS.join(" / ")}、Mol* ${MOLSTAR_VERSION}。`);
  check(uuid.test(text(root.capture_id, "捕获 ID")), "捕获 ID 无效。"); check(typeof root.created_at === "string" && /^\d{4}-\d\d-\d\dT/.test(root.created_at) && Number.isFinite(Date.parse(root.created_at)), "捕获时间无效。");
  const s = object(root.source, ["kind", "project_id", "file_id", "result_id", "task_id", "sha256", "original_sha256", "format", "name"], "来源");
  check(s.kind === "original" || s.kind === "prepared", "仅支持原始结构或 prepared.cif 视图。");
  for (const key of ["project_id", "file_id"]) check(typeof s[key] === "string" && uuid.test(s[key]), `来源 ${key} 无效。`);
  for (const key of ["sha256", "original_sha256"]) check(typeof s[key] === "string" && sha.test(s[key]), `来源 ${key} 无效。`);
  check(s.format === "pdb" || s.format === "cif", "来源格式无效。"); text(s.name, "来源名称");
  if (s.kind === "original") check(s.result_id === null && s.task_id === null && s.sha256 === s.original_sha256, "原始来源的结果 ID 或 SHA 不一致。");
  else check(s.format === "cif" && typeof s.result_id === "string" && uuid.test(s.result_id) && typeof s.task_id === "string" && uuid.test(s.task_id), "派生来源必须指向明确的准备任务和 mmCIF 结果。");
  const m = object(root.model, ["id", "index", "atom_count"], "模型"); text(m.id, "源模型 ID"); number(m.index, "模型索引", 0, true); check(number(m.atom_count, "模型原子数", 1, true) <= 100000, "视图导出最多支持 100,000 个模型原子。");
  const d = object(root.display, ["representation", "color", "waters", "background", "polymer_fallback"], "显示参数");
  check(["cartoon", "molecular-surface", "ball-and-stick", "spacefill"].includes(String(d.representation)), "结构表示无效。"); check(["chain-id", "element-symbol", "residue-name"].includes(String(d.color)), "着色方式无效。"); check(["#f3f6fa", "#ffffff", "#0b1220"].includes(String(d.background)), "背景颜色无效。"); bool(d.waters, "水显示"); bool(d.polymer_fallback, "骨架回退状态");
  const selection = object(root.selection, ["index_semantics", "atom_indices", "count", "chain_key", "residue_key"], "选择");
  check(selection.index_semantics === "molstar-5.13.1-atomic-unit-order", "选择索引命名空间不兼容。"); check(Array.isArray(selection.atom_indices), "选择原子索引必须是数组。"); number(selection.count, "选择数量", 0, true); check(selection.count === selection.atom_indices.length, "选择数量与索引列表不一致。");
  let previous = -1; for (const index of selection.atom_indices) { number(index, "选择索引", 0, true); check(index > previous && index < (m.atom_count as number), "选择索引必须升序、唯一且属于当前模型。"); previous = index; }
  for (const key of ["chain_key", "residue_key"]) if (selection[key] !== null) text(selection[key], key);
  const camera = object(root.camera, ["mode", "fov", "position", "up", "target", "radius", "radiusMax", "fog", "clipFar", "minNear", "minFar"], "相机");
  check(camera.mode === "perspective" || camera.mode === "orthographic", "相机模式无效。"); check(number(camera.fov, "相机 FOV") > 0, "相机 FOV 必须大于零。");
  for (const key of ["position", "up", "target"]) { const vector = camera[key]; check(Array.isArray(vector) && vector.length === 3 && vector.every(item => typeof item === "number" && Number.isFinite(item)), `相机 ${key} 必须包含三个有限数值。`); }
  check((camera.up as number[]).some(item => item !== 0), "相机 up 向量不能为零。"); check((camera.position as number[]).some((item, index) => item !== (camera.target as number[])[index]), "相机位置与目标不能相同。");
  for (const key of ["radius", "radiusMax", "minNear", "minFar"]) number(camera[key], `相机 ${key}`); number(camera.fog, "相机 fog", -Infinity); bool(camera.clipFar, "相机 clipFar");
  const image = object(root.image, ["width", "height", "transparent", "mime_type", "sha256"], "图像"); validateCaptureOptions(image as unknown as CaptureOptions); check(image.mime_type === "image/png" && typeof image.sha256 === "string" && sha.test(image.sha256), "图像类型或 SHA-256 无效。");
  check(new TextEncoder().encode(JSON.stringify(root)).length <= 2 * 1024 * 1024, "视图状态超过 2 MiB 限制。");
  return root as unknown as ViewState;
}
export function assertViewSource(state: ViewState, source: ViewSource) { check((Object.keys(source) as (keyof ViewSource)[]).every(key => state.source[key] === source[key]), "视图的项目、来源或 SHA-256 与当前结构不一致，不能恢复。请打开对应项目与源文件。"); }
export function assertViewModel(state: ViewState, report: StructureReport) {
  const model = report.models.find(item => item.model_id === state.model.id);
  check(model && model.index === state.model.index && model.atom_count === state.model.atom_count, "视图模型 ID、索引或原子数与当前源文件不一致。");
  if (state.selection.chain_key) check(report.chains.some(item => item.key === state.selection.chain_key && item.model_id === model.model_id), "视图链提示不属于所选模型。");
  if (state.selection.residue_key) check(report.residues.some(item => item.key === state.selection.residue_key && item.model_id === model.model_id), "视图残基提示不属于所选模型。");
}
export async function sha256(bytes: ArrayBuffer) { const digest = await crypto.subtle.digest("SHA-256", bytes); return Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, "0")).join(""); }
export const viewArtifactUrl = (id: string, name: ViewArtifact["name"], projectId: string, download = true) => `/api/view-exports/${encodeURIComponent(id)}/artifacts/${name}?project_id=${encodeURIComponent(projectId)}&download=${download}`;
export function downloadBlob(blob: Blob, filename: string) { const url = URL.createObjectURL(blob); const anchor = document.createElement("a"); anchor.href = url; anchor.download = filename; anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); }
