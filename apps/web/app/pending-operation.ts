import type { ProjectFile, ReuseDraft, ReusedTask } from "./iteration-types";

export type PendingScope = { kind: "pdb-import"; projectId: string } | { kind: "task-reuse"; projectId: string; sourceTaskId: string };
export type ImportRequest = { project_id: string; pdb_id: string; request_id: string };
export type ReuseRequest = { project_id: string; draft_fingerprint: string; parameters: Record<string, unknown>; request_id: string };
export type PendingImport = { schema_version: 1; kind: "pdb-import"; created_at: string; payload: ImportRequest };
export type PendingReuse = { schema_version: 1; kind: "task-reuse"; created_at: string; source_task_id: string; payload: ReuseRequest; snapshot: ReuseDraft };
export type PendingOperation = PendingImport | PendingReuse;
export class PendingStorageError extends Error {}
const MAX_BYTES = 2 * 1024 * 1024;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SHA = /^[0-9a-f]{64}$/;
const TOOL_VERSIONS: Record<string, string> = { structure_summary: "0.2.0", residue_mapping: "0.2.0", sequence_summary: "0.2.0", usalign_pairwise: "0.1.0", mafft_msa: "0.1.0", structure_prepare: "0.1.0", atom_distance: "0.1.0" };
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const uuid = (value: unknown): value is string => typeof value === "string" && UUID.test(value);
const sha = (value: unknown): value is string => typeof value === "string" && SHA.test(value);
const keys = (value: Record<string, unknown>, expected: string[]) => Object.keys(value).sort().join("|") === expected.sort().join("|");
function safeJson(value: unknown, depth = 0): boolean {
  if (depth > 12) return false;
  if (value === null || typeof value === "boolean") return true;
  if (typeof value === "string") return value.length <= 100000;
  if (typeof value === "number") return Number.isFinite(value);
  if (Array.isArray(value)) return value.length <= 10000 && value.every(item => safeJson(item, depth + 1));
  return object(value) && Object.keys(value).length <= 100 && Object.entries(value).every(([key, item]) => !["__proto__", "constructor", "prototype"].includes(key) && safeJson(item, depth + 1));
}
function stable(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stable).join(",")}]`;
  if (object(value)) return `{${Object.keys(value).sort().map(key => `${JSON.stringify(key)}:${stable(value[key])}`).join(",")}}`;
  return JSON.stringify(value);
}
const equal = (a: unknown, b: unknown) => stable(a) === stable(b);
export function canonicalPdbId(value: string): string | null {
  const text = value.trim();
  if (/^[1-9][a-z0-9]{3}$/i.test(text)) return `pdb_0000${text.toLowerCase()}`;
  return /^pdb_[a-z0-9]{8}$/i.test(text) ? text.toLowerCase() : null;
}
export function pendingKey(scope: PendingScope) {
  return `structuralab.pending.v1:${scope.kind}:${encodeURIComponent(scope.projectId)}:${scope.kind === "task-reuse" ? encodeURIComponent(scope.sourceTaskId) : ""}`;
}
export function validatePending(value: unknown, scope: PendingScope): PendingOperation {
  const bad = () => new PendingStorageError("保存的未确认请求损坏、版本不兼容或不属于当前项目。未自动提交；请明确放弃该记录后再发起新操作。");
  if (!object(value) || !safeJson(value) || value.schema_version !== 1 || value.kind !== scope.kind || typeof value.created_at !== "string" || !Number.isFinite(Date.parse(value.created_at)) || !object(value.payload)) throw bad();
  const payload = value.payload;
  if (payload.project_id !== scope.projectId || !uuid(payload.project_id) || !uuid(payload.request_id)) throw bad();
  if (scope.kind === "pdb-import") {
    if (!keys(value, ["schema_version", "kind", "created_at", "payload"]) || !keys(payload, ["project_id", "pdb_id", "request_id"]) || typeof payload.pdb_id !== "string" || payload.pdb_id !== payload.pdb_id.trim() || !canonicalPdbId(payload.pdb_id)) throw bad();
  } else {
    if (!keys(value, ["schema_version", "kind", "created_at", "source_task_id", "payload", "snapshot"]) || value.source_task_id !== scope.sourceTaskId || !uuid(value.source_task_id) || !keys(payload, ["project_id", "draft_fingerprint", "parameters", "request_id"]) || !sha(payload.draft_fingerprint) || !object(payload.parameters)) throw bad();
    const draft = value.snapshot;
    if (!object(draft) || !keys(draft, ["source_task_id", "project_id", "tool_id", "tool_version", "source_status", "inputs", "parameters", "draft_fingerprint", "warnings"]) || draft.project_id !== scope.projectId || draft.source_task_id !== scope.sourceTaskId || typeof draft.tool_id !== "string" || TOOL_VERSIONS[draft.tool_id] !== draft.tool_version || draft.draft_fingerprint !== payload.draft_fingerprint || !["completed", "failed", "cancelled", "interrupted"].includes(String(draft.source_status)) || !object(draft.parameters) || !Array.isArray(draft.warnings) || !draft.warnings.every(item => typeof item === "string") || !Array.isArray(draft.inputs)) throw bad();
    const roles = draft.tool_id === "usalign_pairwise" ? ["mobile", "reference"] : ["primary"];
    if (draft.inputs.length !== roles.length || !draft.inputs.every((input, index) => object(input) && keys(input, ["role", "file_id", "sha256", "name", "format", "version"]) && input.role === roles[index] && uuid(input.file_id) && sha(input.sha256) && typeof input.name === "string" && input.name.length > 0 && ["pdb", "cif", "fasta"].includes(String(input.format)) && Number.isInteger(input.version) && Number(input.version) > 0)) throw bad();
  }
  return value as PendingOperation;
}
function storage(): Storage {
  try { return window.sessionStorage; } catch { throw new PendingStorageError("当前浏览器会话存储不可用，无法安全保留确认请求。请允许本地会话存储后重新检查；当前不会提交新操作。"); }
}
export function readPending(scope: PendingScope): PendingOperation | null {
  let raw: string | null;
  try { raw = storage().getItem(pendingKey(scope)); } catch (reason) { if (reason instanceof PendingStorageError) throw reason; throw new PendingStorageError("无法读取本地会话中的未确认请求。请恢复会话存储后重新检查；当前不会提交新操作。"); }
  if (raw === null) return null;
  if (raw.length > MAX_BYTES) throw new PendingStorageError("保存的未确认请求超过大小限制。未自动提交，请明确放弃该记录后再发起新操作。");
  let parsed: unknown; try { parsed = JSON.parse(raw); } catch { throw new PendingStorageError("保存的未确认请求不是有效 JSON。未自动提交，请明确放弃该记录后再发起新操作。"); }
  return validatePending(parsed, scope);
}
export function writePending(scope: PendingScope, operation: PendingOperation) {
  validatePending(operation, scope);
  const previous = readPending(scope);
  if (previous && !equal(previous, operation)) throw new PendingStorageError("当前项目已有另一份未确认请求。请关闭并重新打开弹窗确认原请求，或明确放弃它后再开始。");
  const raw = JSON.stringify(operation);
  if (raw.length > MAX_BYTES) throw new PendingStorageError("请求过大，无法保留安全重试记录；当前不会提交。");
  try { const local = storage(); local.setItem(pendingKey(scope), raw); if (local.getItem(pendingKey(scope)) !== raw) throw new Error(); } catch { throw new PendingStorageError("无法保存本地会话确认记录，可能是存储被禁用或空间不足；当前不会提交。请恢复存储后重试。"); }
}
export function clearPending(scope: PendingScope, requestId?: string) {
  if (requestId) { const previous = readPending(scope); if (previous && previous.payload.request_id !== requestId) throw new PendingStorageError("本地已存在另一份未确认请求，已保留该记录。"); }
  try { const local = storage(); local.removeItem(pendingKey(scope)); if (local.getItem(pendingKey(scope)) !== null) throw new Error(); } catch { throw new PendingStorageError("无法清除本地确认记录。下次打开仍会核对同一次请求，不会自动创建新的操作。"); }
}
export function definiteFailure(_kind: PendingScope["kind"], status: number, previouslyUnconfirmed = false) {
  // A failed retry says nothing about an earlier request still committing.
  // Gateways can also replace an already-committed response with any 5xx.
  return !previouslyUnconfirmed && status >= 400 && status < 500 && status !== 408;
}
export function assertImportResponse(file: ProjectFile, operation: PendingImport) {
  const source = file?.import_source; const canonical = canonicalPdbId(operation.payload.pdb_id);
  if (!file || !uuid(file.id) || file.project_id !== operation.payload.project_id || file.format !== "cif" || !sha(file.sha256) || !Number.isSafeInteger(file.size) || file.size < 1 || !Number.isInteger(file.version) || file.version < 1 || !source || source.provider !== "rcsb_pdb" || source.canonical_id !== canonical || canonicalPdbId(source.entry_id) !== canonical || source.requested_id !== operation.payload.pdb_id || source.url !== `https://files.rcsb.org/download/${canonical}.cif` || source.sha256 !== file.sha256 || source.size !== file.size) throw new Error("返回文件与原导入请求的项目、PDB 身份或校验值不一致。尚未确认成功，请保留原请求重试。");
}
export function assertReuseResponse(task: ReusedTask, operation: PendingReuse) {
  const draft = operation.snapshot; const primary = draft.inputs[0]; const reference = draft.inputs.find(input => input.role === "reference"); const reuse = task?.reuse;
  if (!task || !uuid(task.id) || task.id === operation.source_task_id || task.project_id !== draft.project_id || task.tool_id !== draft.tool_id || task.tool_version !== draft.tool_version || task.file_id !== primary.file_id || task.input_sha256 !== primary.sha256 || (task.reference_file_id || null) !== (reference?.file_id || null) || !equal(task.inputs, draft.inputs) || !equal(task.parameters, operation.payload.parameters) || !reuse || reuse.source_task_id !== operation.source_task_id || reuse.source_tool_version !== draft.tool_version || !equal(reuse.source_inputs, draft.inputs) || !equal(reuse.source_parameters, draft.parameters) || reuse.parameters_changed !== !equal(draft.parameters, operation.payload.parameters)) throw new Error("返回任务与原确认请求的工具、输入、参数或来源不一致。尚未确认成功，请保留原请求重试。");
}
