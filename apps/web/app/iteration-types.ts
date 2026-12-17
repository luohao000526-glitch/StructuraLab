import type { ScientificFile, TaskInput, TaskRecord } from "./science-types";

export type ImportSource = { provider: "rcsb_pdb"; requested_id: string; canonical_id: string; entry_id: string; url: string; retrieved_at: string; sha256: string; size: number; etag: string | null; last_modified: string | null };
export type ProjectFile = ScientificFile & { project_id: string; size: number; created_at: string; validation: { status: string; checks: string[]; warnings: string[] }; import_source?: ImportSource | null };
export type SourceAtom = {
  source_atom_index: number; source_row: number; source_row_kind: "pdb_line" | "atom_site_row";
  model_id: string; model_index: number; chain_key: string; residue_key: string; segment_index: number;
  serial: string | number | null; auth_asym_id: string; label_asym_id: string | null; auth_seq_id: string; label_seq_id: string | null;
  insertion_code: string; auth_comp_id: string | null; label_comp_id: string | null; comp_id: string;
  name: string; auth_atom_id: string | null; label_atom_id: string | null; altloc: string; element: string; group_pdb: string; kind: string;
  x: number; y: number; z: number; occupancy?: number | null; raw_coordinates?: unknown; source_fields?: Record<string, unknown>;
};
export type AtomModel = { model_id: string; model_index: number; atom_count: number; viewer_compatible?: boolean; viewer_unavailable_reason?: string | null };
export type AtomOptions = { schema_version: number; input: { sha256: string; format: string; atom_count: number; file_id?: string }; models: AtomModel[]; atoms: SourceAtom[]; warnings?: string[] };
export type DistanceParameters = { model_id: string; atom_a_index: number; atom_b_index: number };
export type DistanceReport = { schema_version: number; input: { sha256: string; format: string; atom_count: number; file_id?: string }; parameters: DistanceParameters; model: AtomModel; atom_a: SourceAtom; atom_b: SourceAtom; delta: { x: number; y: number; z: number }; distance_angstrom: number; method: Record<string, unknown>; warnings: string[]; source_warnings?: string[]; tool?: { name?: string; version?: string }; limitations?: string[] };
export type ReuseDraft = { source_task_id: string; project_id: string; tool_id: string; tool_version: string; source_status: string; inputs: TaskInput[]; parameters: Record<string, unknown>; draft_fingerprint: string; warnings: string[] };
export type ReusedTask = TaskRecord & { reuse?: { source_task_id: string; parameters_changed?: boolean; [key: string]: unknown } | null };
export class FeatureApiError extends Error { constructor(message: string, public status: number) { super(message); } }
export async function featureApi<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, { cache: "no-store", ...options });
  if (!response.ok) {
    let message = `请求失败（${response.status}）`;
    try { const body = await response.json(); message = typeof body.detail === "string" ? body.detail : Array.isArray(body.detail) ? body.detail.map((item: { msg: string }) => item.msg).join("；") : message; } catch { /* Keep HTTP status for non-JSON errors. */ }
    throw new FeatureApiError(message, response.status);
  }
  return response.json();
}
export const atomName = (atom: SourceAtom) => `#${atom.source_atom_index} · ${atom.auth_asym_id || "∅"}:${atom.auth_seq_id}${atom.insertion_code} ${atom.comp_id} / ${atom.name} · alt ${atom.altloc || "∅"}`;
