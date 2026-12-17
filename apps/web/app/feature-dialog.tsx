"use client";
import { useLayoutEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";

const controlSelector = 'button,input:not([type="hidden"]),select,textarea,a[href],summary,[tabindex]';
function available(element: HTMLElement) {
  return element.tabIndex >= 0 && !element.matches(":disabled") && !element.closest('[inert],[hidden],[aria-hidden="true"]') && element.getClientRects().length > 0 && getComputedStyle(element).visibility !== "hidden";
}
function controls(section: HTMLElement) { return Array.from(section.querySelectorAll<HTMLElement>(controlSelector)).filter(available); }

export default function FeatureDialog({ title, subtitle, children, onClose, locked = false, returnFocus }: { title: string; subtitle?: string; children: ReactNode; onClose: () => void; locked?: boolean; returnFocus?: HTMLElement | null }) {
  const root = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const section = root.current; if (!section) return;
    const previous = returnFocus || (document.activeElement instanceof HTMLElement ? document.activeElement : null);
    const overflow = document.body.style.overflow; document.body.style.overflow = "hidden";
    const focusAvailable = () => {
      const candidates = controls(section);
      const preferred = candidates.find(element => element.hasAttribute("data-initial-focus"));
      for (const candidate of preferred ? [preferred, ...candidates.filter(element => element !== preferred)] : candidates) {
        candidate.focus({ preventScroll: true }); if (document.activeElement === candidate) return;
      }
      section.focus({ preventScroll: true });
    };
    const repairFocus = () => {
      const active = document.activeElement;
      if (active === section || active instanceof HTMLElement && section.contains(active) && available(active)) return;
      focusAvailable();
    };
    // Establish focus before paint, including while restored controls are
    // disabled. Later mutations must not leave focus on a disabled/removed
    // submit button; the enabled "stop waiting" action remains reachable.
    focusAvailable();
    const observer = new MutationObserver(repairFocus);
    observer.observe(section, { subtree: true, childList: true, attributes: true, attributeFilter: ["disabled", "hidden", "inert", "tabindex", "aria-hidden", "style", "class"] });
    document.addEventListener("focusin", repairFocus);
    return () => {
      observer.disconnect(); document.removeEventListener("focusin", repairFocus); document.body.style.overflow = overflow;
      // Parent inert attributes are removed by the same React commit. Restore
      // after it completes, without stealing focus from a replacement dialog.
      queueMicrotask(() => { if (previous?.isConnected && !previous.closest("[inert]") && !document.querySelector('[role="dialog"][aria-modal="true"]')) previous.focus({ preventScroll: true }); });
    };
  }, [returnFocus]);
  return <div className="feature-dialog-backdrop" onMouseDown={event => { if (event.target === event.currentTarget && !locked) onClose(); }}><section ref={root} tabIndex={-1} className="feature-dialog panel" role="dialog" aria-modal="true" aria-label={title} onKeyDown={event => {
    if (event.nativeEvent.isComposing || event.keyCode === 229) { event.stopPropagation(); return; }
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); if (!locked) onClose(); }
    if (event.key === "Tab" && root.current) { const candidates = controls(root.current); const first = candidates[0]; const last = candidates.at(-1); if (!first) { event.preventDefault(); root.current.focus(); } else if (!candidates.includes(document.activeElement as HTMLElement)) { event.preventDefault(); (event.shiftKey ? last : first)?.focus(); } else if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); } else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); } }
  }}><div className="section-heading"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div><button className="icon-button" aria-label={`关闭${title}`} disabled={locked} onClick={onClose}><X size={19} /></button></div>{children}</section></div>;
}
