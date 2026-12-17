"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import type { StructureReport } from "./science-types";
import { assertViewModel, assertViewSource, defaultViewDisplay, parseViewState, type SavedView, type ViewRestore, type ViewSource, type ViewState } from "./view-state";

export function useViewControls(source: ViewSource | null, report: StructureReport | null, setModel: (value: string) => void, setChain: (value: string) => void, setResidue: (value: string) => void, savedView?: SavedView, waters = false) {
  const [display, setDisplay] = useState(() => defaultViewDisplay(waters));
  const [restoreRequest, setRestoreRequest] = useState<ViewRestore | null>(null);
  const [locked, setLocked] = useState(false);
  const [selectionRevision, setSelectionRevision] = useState(0);
  const [restoreError, setRestoreError] = useState("");
  const applied = useRef("");
  const identity = source ? `${source.project_id}:${source.kind}:${source.file_id}:${source.result_id}:${source.sha256}` : "";
  useEffect(() => { setDisplay(defaultViewDisplay(waters)); setRestoreRequest(null); setLocked(false); setRestoreError(""); applied.current = ""; }, [identity, waters]);
  const restore = useCallback((value: ViewState) => {
    const state = parseViewState(value);
    if (!source || !report) throw new Error("源结构尚未完成验证，请等待加载后恢复。");
    assertViewSource(state, source); assertViewModel(state, report);
    setRestoreError(""); setLocked(true); setDisplay(state.display); setModel(state.model.id); setChain(state.selection.chain_key || ""); setResidue(state.selection.residue_key || "");
    setRestoreRequest({ nonce: crypto.randomUUID(), state });
  }, [identity, report, setModel, setChain, setResidue]);
  useEffect(() => {
    if (!savedView || !source || !report || applied.current === savedView.id) return;
    applied.current = savedView.id;
    try { restore(savedView.state); } catch (reason) { setRestoreError(reason instanceof Error ? reason.message : "保存的视图恢复失败。"); setLocked(false); }
  }, [savedView, identity, report, restore]);
  return { display, setDisplay, restoreRequest, locked, setLocked, restore, restoreError, selectionRevision, selectionChanged: () => setSelectionRevision(value => value + 1) };
}
