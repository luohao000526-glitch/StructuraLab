import test from 'node:test';
import assert from 'node:assert/strict';
import { assertImportResponse, assertReuseResponse, canonicalPdbId, clearPending, definiteFailure, pendingKey, readPending, validatePending, writePending } from '../app/pending-operation.ts';

const projectId = '11111111-1111-4111-8111-111111111111';
const sourceTaskId = '22222222-2222-4222-8222-222222222222';
const fileId = '33333333-3333-4333-8333-333333333333';
const requestId = '44444444-4444-4444-8444-444444444444';
const newTaskId = '55555555-5555-4555-8555-555555555555';
const scope = { kind: 'task-reuse', projectId, sourceTaskId };
const importScope = { kind: 'pdb-import', projectId };
function fakeStorage() {
  const data = new Map();
  const local = { getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, value), removeItem: key => data.delete(key) };
  globalThis.window = { sessionStorage: local };
  return local;
}
function operation() {
  const inputs = [{ role: 'primary', file_id: fileId, name: 'source.pdb', format: 'pdb', version: 1, sha256: 'a'.repeat(64) }];
  const snapshot = { source_task_id: sourceTaskId, project_id: projectId, tool_id: 'atom_distance', tool_version: '0.1.0', source_status: 'completed', inputs, parameters: { model_id: '12', atom_a_index: 11, atom_b_index: 16 }, draft_fingerprint: 'b'.repeat(64), warnings: [] };
  return { schema_version: 1, kind: 'task-reuse', created_at: '2026-11-17T01:00:00Z', source_task_id: sourceTaskId, snapshot, payload: { project_id: projectId, draft_fingerprint: snapshot.draft_fingerprint, parameters: { ...snapshot.parameters, atom_b_index: 14 }, request_id: requestId } };
}
function importOperation() { return { schema_version: 1, kind: 'pdb-import', created_at: '2026-11-17T01:00:00Z', payload: { project_id: projectId, pdb_id: '1CRN', request_id: requestId } }; }
function response(op = operation()) {
  return { id: newTaskId, project_id: projectId, file_id: fileId, reference_file_id: null, tool_id: op.snapshot.tool_id, tool_version: op.snapshot.tool_version, inputs: structuredClone(op.snapshot.inputs), input_sha256: 'a'.repeat(64), parameters: structuredClone(op.payload.parameters), reuse: { source_task_id: sourceTaskId, source_tool_version: op.snapshot.tool_version, source_parameters: structuredClone(op.snapshot.parameters), source_inputs: structuredClone(op.snapshot.inputs), parameters_changed: true } };
}
test('session roundtrip retains original UUID, parameters and snapshot after reopening', () => {
  fakeStorage(); const op = operation(); writePending(scope, op); const restored = readPending(scope);
  assert.deepEqual(restored, op); assert.notEqual(restored, op); writePending(scope, restored);
  assertReuseResponse(response(op), restored); clearPending(scope, requestId); assert.equal(readPending(scope), null);
});
test('storage keys isolate operation kind, project and historical task', () => {
  fakeStorage(); writePending(scope, operation());
  for (const other of [importScope, { ...scope, projectId: newTaskId }, { ...scope, sourceTaskId: newTaskId }]) assert.equal(readPending(other), null);
  assert.equal(new Set([scope, importScope, { ...scope, projectId: newTaskId }, { ...scope, sourceTaskId: newTaskId }].map(pendingKey)).size, 4);
});
for (const [label, change] of [
  ['schema version', op => { op.schema_version = 99; }],
  ['tool version', op => { op.snapshot.tool_version = '99.0.0'; }],
  ['source task', op => { op.source_task_id = newTaskId; }],
  ['project', op => { op.payload.project_id = newTaskId; }],
  ['fingerprint', op => { op.payload.draft_fingerprint = 'c'.repeat(64); }],
  ['input roles', op => { op.snapshot.inputs[0].role = 'reference'; }],
  ['input hash', op => { op.snapshot.inputs[0].sha256 = 'bad'; }],
  ['extra submit field', op => { op.payload.file_id = fileId; }],
  ['nonfinite parameter', op => { op.payload.parameters.atom_b_index = Infinity; }],
]) test(`invalid stored ${label} cannot be replayed or silently replaced`, () => {
  const local = fakeStorage(); const op = operation(); change(op);
  assert.throws(() => validatePending(op, scope));
  if (label !== 'nonfinite parameter') { local.setItem(pendingKey(scope), JSON.stringify(op)); assert.throws(() => readPending(scope)); assert.throws(() => writePending(scope, operation())); assert.notEqual(local.getItem(pendingKey(scope)), null); }
});
test('malformed and oversized local records require explicit discard', () => {
  const local = fakeStorage();
  for (const raw of ['{invalid', 'x'.repeat(2 * 1024 * 1024 + 1)]) { local.setItem(pendingKey(scope), raw); assert.throws(() => readPending(scope)); assert.equal(local.getItem(pendingKey(scope)), raw); clearPending(scope); assert.equal(readPending(scope), null); }
});
test('unavailable or full session storage blocks safe write', () => {
  globalThis.window = {}; Object.defineProperty(window, 'sessionStorage', { get() { throw new Error('denied'); } }); assert.throws(() => readPending(scope), /会话存储不可用/);
  const local = fakeStorage(); local.setItem = () => { throw new Error('quota'); }; assert.throws(() => writePending(scope, operation()), /不会提交/);
});
test('a stale caller cannot overwrite or clear another outstanding request', () => {
  fakeStorage(); writePending(scope, operation()); const other = operation(); other.payload.request_id = newTaskId;
  assert.throws(() => writePending(scope, other)); assert.throws(() => clearPending(scope, newTaskId)); assert.equal(readPending(scope).payload.request_id, requestId);
});
test('import confirmation verifies PDB identity, origin, project and hash', () => {
  fakeStorage(); const op = importOperation(); writePending(importScope, op);
  const file = { id: fileId, project_id: projectId, format: 'cif', sha256: 'a'.repeat(64), size: 100, version: 1, import_source: { provider: 'rcsb_pdb', requested_id: '1CRN', canonical_id: 'pdb_00001crn', entry_id: '1CRN', url: 'https://files.rcsb.org/download/pdb_00001crn.cif', sha256: 'a'.repeat(64), size: 100 } };
  assertImportResponse(file, op);
  for (const change of [f => { f.project_id = newTaskId; }, f => { f.import_source.entry_id = '1STP'; }, f => { f.import_source.url = 'https://example.com/1CRN.cif'; }, f => { f.import_source.sha256 = 'b'.repeat(64); }]) { const forged = structuredClone(file); change(forged); assert.throws(() => assertImportResponse(forged, op)); }
  assert.equal(canonicalPdbId('1CRN'), 'pdb_00001crn'); assert.equal(canonicalPdbId('pdb_00001CrN'), 'pdb_00001crn'); assert.equal(canonicalPdbId('https://example.com'), null);
});
for (const [label, change] of [
  ['project', task => { task.project_id = newTaskId; }],
  ['source', task => { task.reuse.source_task_id = fileId; }],
  ['tool version', task => { task.tool_version = '0.2.0'; }],
  ['parameters', task => { task.parameters.atom_b_index = 16; }],
  ['input', task => { task.inputs[0].file_id = newTaskId; }],
  ['provenance hash', task => { task.reuse.source_inputs[0].sha256 = 'c'.repeat(64); }],
  ['source parameters', task => { task.reuse.source_parameters.model_id = '1'; }],
  ['changed flag', task => { task.reuse.parameters_changed = false; }],
]) test(`reuse confirmation rejects mismatched ${label} and retains original request`, () => {
  fakeStorage(); const op = operation(); writePending(scope, op); const task = response(op); change(task);
  assert.throws(() => assertReuseResponse(task, op)); assert.deepEqual(readPending(scope), op);
});
test('reference input is independently checked for two-input reuse', () => {
  const op = operation(); op.snapshot.tool_id = 'usalign_pairwise'; op.snapshot.inputs[0].role = 'mobile'; op.snapshot.inputs.push({ ...op.snapshot.inputs[0], role: 'reference', file_id: newTaskId, sha256: 'c'.repeat(64) });
  const task = response(op); task.reference_file_id = newTaskId; assertReuseResponse(task, op); task.inputs[1].sha256 = 'd'.repeat(64); assert.throws(() => assertReuseResponse(task, op));
});
test('only definite rejection clears pending requests, unknown server/network failure remains confirmable', () => {
  for (const kind of ['pdb-import', 'task-reuse']) { for (const status of [400, 404, 409, 413, 422, 429]) assert.equal(definiteFailure(kind, status), true); for (const status of [0, 200, 408, 500, 502, 503, 504]) assert.equal(definiteFailure(kind, status), false); }
});
test('rejected confirmation attempts never discard an earlier unconfirmed operation', () => {
  for (const kind of ['pdb-import', 'task-reuse']) for (const status of [0, 400, 404, 409, 413, 422, 429, 500, 502, 503, 504]) assert.equal(definiteFailure(kind, status, true), false);
});
