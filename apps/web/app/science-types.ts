export type ScientificFile = { id: string; name: string; format: string; sha256: string; source_type: string; version: number };
export type Counts = { model_count?: number; chain_count: number; residue_count: number; polymer_residue_count: number; atom_count: number; ligand_count: number; metal_count: number; water_count: number; altloc_atom_count: number };
export type Residue = { key: string; model_id: string; auth_asym_id: string; label_asym_id: string | null; auth_seq_id: string; label_seq_id: string | null; insertion_code: string; comp_id: string; auth_comp_id?: string | null; label_comp_id?: string | null; kind: "polymer" | "ligand" | "water" | "metal"; atom_count: number; altlocs: string[]; one_letter?: string; atoms: { name: string; auth_atom_id?: string | null; label_atom_id?: string | null; element: string; altloc: string; x: number; y: number; z: number }[] };
export type StructureReport = {
  metadata: { entry_id: string | null; title: string | null; experimental_method: string | null; resolution: number | null; structure_type: string; classification_basis: string };
  summary: Counts;
  models: (Counts & { model_id: string; index: number })[];
  chains: { key: string; model_id: string; auth_asym_id: string; label_asym_ids: string[]; residue_count: number; polymer_residue_count: number; atom_count: number; sequence: string }[];
  residues: Residue[]; ligands: Residue[]; metals: Residue[]; waters: Residue[];
  missing_residues: Record<string, unknown>[]; warnings: string[]; parser_version: string; input_sha256: string; source_type: string;
};
export type RouteContext = { fileId?: string; taskId?: string; viewId?: string; sceneId?: string; plateId?: string; draftTaskId?: string; focusUpload?: boolean };
export type Navigate = (id: string, context?: RouteContext) => void;
export type ToolDefinition = { tool_id: string; name: string; description: string; version: string; category: string; available?: boolean; unavailable_reason?: string | null; input_schema: Record<string, unknown>; parameter_schema: Record<string, unknown> };
export type TaskInput = { role: string; file_id: string; sha256: string; name: string; format: string; version: number };
export type TaskResult = { id: string; name: string; size: number; sha256: string; download_url: string; kind?: string; media_type?: string; format?: string };
export type TaskState = "queued" | "running" | "cancelling" | "completed" | "failed" | "cancelled" | "interrupted";
export type TaskStatusCounts = Record<TaskState, number>;
export type TaskSummary = { id: string; project_id: string; file_id: string; reference_file_id: string | null; tool_id: string; tool_version: string; status: TaskState; input_sha256: string; created_at: string; started_at: string | null; finished_at: string | null; inputs: TaskInput[] };
export type TaskSummaryPage = { items: TaskSummary[]; next_cursor: string | null; snapshot_cursor: string; total: number; status_counts: TaskStatusCounts };
export const emptyTaskCounts = (): TaskStatusCounts => ({ queued: 0, running: 0, cancelling: 0, completed: 0, failed: 0, cancelled: 0, interrupted: 0 });
export type TaskRecord = { reuse?: { source_task_id: string; source_tool_version: string; source_parameters: Record<string, unknown>; source_inputs: TaskInput[]; parameters_changed: boolean }; id: string; project_id: string; file_id: string; reference_file_id?: string | null; inputs?: TaskInput[]; tool_id: string; tool_version: string; status: string; input_sha256: string; parameters: Record<string, unknown>; created_at: string; started_at: string | null; finished_at: string | null; error: string | null; logs: { timestamp: string; level: string; message: string }[]; results: TaskResult[] };
export type AlignmentSourceID = { key: string; model_id: string; auth_asym_id: string; label_asym_id: string | null; auth_seq_id: string; label_seq_id: string | null; insertion_code: string; comp_id: string; segment_index: number; selected_altloc: string; selected_atom_serial: string | number | null; x: number; y: number; z: number; index: number };
export type AlignmentReport = {
  schema_version: string; method: string; tool: { name: string; version: string; executable_sha256: string; source_url: string };
  selection_policy: Record<string, unknown>;
  mobile: { file_id: string; input_sha256: string; model_id: string; auth_asym_id: string; length: number; excluded_count: number };
  reference: { file_id: string; input_sha256: string; model_id: string; auth_asym_id: string; length: number; excluded_count: number };
  metrics: { aligned_length: number; rmsd_angstrom: number; recomputed_rmsd_angstrom: number; tm_score_mobile: number; tm_score_reference: number; sequence_identity: number };
  transform: { rotation: number[][]; translation: number[]; convention: string };
  alignment: { mobile: string; reference: string; markers: string };
  pairs: { mobile: AlignmentSourceID; reference: AlignmentSourceID; distance_angstrom: number }[];
  warnings: string[]; limitations: string[];
};
export const taskLabels: Record<string, string> = { queued: "排队中", running: "运行中", cancelling: "正在取消", completed: "已完成", failed: "失败", cancelled: "已取消", interrupted: "服务中断" };
export type MsaSequenceType = "protein" | "dna" | "rna";
export type MsaRecord = { row_id: string; record_index: number; source_id: string; source_header: string; source_sequence: string; aligned_sequence: string; source_length: number; gap_count: number; source_to_alignment: number[]; alignment_to_source: (number | null)[] };
export type MsaReport = {
  schema_version: string; method: string;
  tool: { name: string; version: string; wrapper_version: string; runtime_sha256: string; source_url: string };
  parameters: { sequence_type: MsaSequenceType; strategy: "fft-ns-2"; threads: 1; preserve_case: true };
  input: { file_id?: string; sha256: string; record_count: number; total_symbols: number };
  metrics: { sequence_count: number; column_count: number; total_source_symbols: number; gap_count: number; gap_fraction: number };
  records: MsaRecord[];
  columns: { column: number; gap_count: number; non_gap_count: number; counts: Record<string, number> }[];
  policy: Record<string, unknown>; execution: Record<string, unknown>; warnings: string[]; limitations: string[];
};
export const toolLabels: Record<string, string> = { structure_summary: "结构解析报告", residue_mapping: "残基编号映射", sequence_summary: "FASTA 序列报告", usalign_pairwise: "US-align 双结构比对", mafft_msa: "MAFFT 多序列比对", structure_prepare: "结构准备与坐标筛选", atom_distance: "两原子源坐标测距" };
export function taskDestination(toolId: string) { return toolId === "usalign_pairwise" ? "alignment" : toolId === "mafft_msa" ? "sequence" : toolId === "structure_prepare" ? "preparation" : toolId === "atom_distance" ? "explorer" : "workflow"; }
export const activeTaskStates = new Set(["queued", "running", "cancelling"]);
export class ScienceApiError extends Error { constructor(message: string, public status: number) { super(message); } }
export async function scienceApi<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, { cache: "no-store", ...options });
  if (!response.ok) {
    let message = `请求失败（${response.status}）`;
    try { const body = await response.json(); message = typeof body.detail === "string" ? body.detail : Array.isArray(body.detail) ? body.detail.map((item: { msg: string }) => item.msg).join("；") : message; } catch { /* preserve status */ }
    throw new ScienceApiError(message, response.status);
  }
  return response.json();
}
export function residueIdentity(residue: Residue) { return `${residue.auth_asym_id || "∅"}:${residue.auth_seq_id}${residue.insertion_code} ${residue.comp_id}`; }
