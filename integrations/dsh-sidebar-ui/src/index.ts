/**
 * DeepSeek Harness (dsh) Client Cordis Plugin:
 * Registers a left-sidebar button with a live execution-state badge and opens
 * the dsh-memgraph real-time execution flow UI either as a floating Modal (default)
 * or docked into DSH's right sidebar via `ctx.sidebarRight.openTab`.
 */

export interface MemGraphSidebarConfig {
  /** Base URL of `dsh-memgraph serve` HTTP Daemon (default: http://127.0.0.1:18765) */
  daemonUrl?: string;
  /** Button label shown in DSH left sidebar */
  label?: string;
  /** Default view when clicking the sidebar button: 'modal' | 'dock' */
  defaultMode?: "modal" | "dock";
  /** Target UI slot name in DSH ui-sidebar */
  sidebarSlot?: string;
}

export interface DshClientContext {
  on?(event: "dispose" | string, listener: () => void): () => void;
  uiSlots?: {
    register?(slot: string, entry: Record<string, unknown>): (() => void) | void;
  };
  slots?: {
    register?(slot: string, entry: Record<string, unknown>): (() => void) | void;
  };
  sidebarRight?: {
    openTab?(tabType: string, options: { params?: Record<string, unknown>; title?: string }): void;
    closeTab?(tabId: string): void;
  };
  sidebarRightTabs?: {
    register?(tabType: string, definition: Record<string, unknown>): (() => void) | void;
  };
}

interface LiveStatus {
  busy: boolean;
  status: string;
  pipeline: string | null;
  current_stage_label: string | null;
}

export const name = "dsh-memgraph-sidebar-ui";

const GRAPH_ICON_SVG = `
<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
  <circle cx="5" cy="12" r="2.5"></circle>
  <circle cx="12" cy="5" r="2.5"></circle>
  <circle cx="19" cy="12" r="2.5"></circle>
  <circle cx="12" cy="19" r="2.5"></circle>
  <line x1="7.1" y1="10.2" x2="10.2" y2="7.1"></line>
  <line x1="13.8" y1="7.1" x2="16.9" y2="10.2"></line>
  <line x1="7.1" y1="13.8" x2="10.2" y2="16.9"></line>
  <line x1="13.8" y1="16.9" x2="16.9" y2="13.8"></line>
</svg>`.trim();

const MODAL_STYLE_ID = "dsh-memgraph-modal-styles";

function ensureModalStyles(): void {
  if (typeof document === "undefined" || document.getElementById(MODAL_STYLE_ID)) return;
  const style = document.createElement("style");
  style.id = MODAL_STYLE_ID;
  style.textContent = `
    .dsh-mg-backdrop {
      position: fixed; inset: 0; z-index: 9999;
      background: rgba(5, 9, 20, 0.72); backdrop-filter: blur(4px);
      display: flex; align-items: center; justify-content: center;
      padding: 20px;
    }
    .dsh-mg-modal {
      width: min(1240px, 94vw); height: min(780px, 90vh);
      background: #0b1020; border: 1px solid #2a3c66; border-radius: 14px;
      box-shadow: 0 24px 70px rgba(0, 0, 0, 0.65);
      display: flex; flex-direction: column; overflow: hidden;
    }
    .dsh-mg-modal-bar {
      display: flex; align-items: center; justify-content: space-between;
      padding: 8px 14px; background: #121a2e; border-bottom: 1px solid #253457;
      color: #e6edf7; font-size: 13px; font-weight: 600;
    }
    .dsh-mg-modal-actions { display: flex; gap: 8px; }
    .dsh-mg-modal-btn {
      background: #1a2645; color: #e6edf7; border: 1px solid #304574;
      border-radius: 6px; padding: 4px 10px; cursor: pointer; font-size: 12px;
    }
    .dsh-mg-modal-btn:hover { border-color: #38bdf8; }
    .dsh-mg-iframe { width: 100%; height: 100%; border: none; flex: 1; background: #0b1020; }
    .dsh-mg-sidebar-btn {
      position: relative; display: inline-flex; align-items: center; gap: 8px;
      width: 100%; padding: 8px 10px; border-radius: 8px; border: 1px solid transparent;
      background: transparent; color: inherit; cursor: pointer; font-size: 13px;
    }
    .dsh-mg-sidebar-btn:hover { background: rgba(99, 102, 241, 0.14); border-color: rgba(99, 102, 241, 0.35); }
    .dsh-mg-badge {
      width: 8px; height: 8px; border-radius: 50%; margin-left: auto;
      background: #64748b; transition: background 0.2s;
    }
    .dsh-mg-badge.running { background: #38bdf8; box-shadow: 0 0 8px #38bdf8; }
    .dsh-mg-badge.done { background: #22c55e; }
    .dsh-mg-badge.error { background: #f43f5e; }
  `;
  document.head.appendChild(style);
}

export function apply(ctx: DshClientContext, rawConfig: MemGraphSidebarConfig = {}): void {
  const daemonUrl = (rawConfig.daemonUrl || "http://127.0.0.1:18765").replace(/\/+$/, "");
  const label = rawConfig.label || "记忆图谱流程";
  const defaultMode = rawConfig.defaultMode || "modal";
  const sidebarSlot = rawConfig.sidebarSlot || "sidebar.panellist.actions";

  let modalBackdrop: HTMLDivElement | null = null;
  let badgeEl: HTMLSpanElement | null = null;
  let buttonEl: HTMLButtonElement | null = null;
  let eventSource: EventSource | null = null;
  let liveStatus: LiveStatus = {
    busy: false,
    status: "idle",
    pipeline: null,
    current_stage_label: null,
  };

  function updateBadgeVisual(): void {
    if (!badgeEl || !buttonEl) return;
    badgeEl.className = "dsh-mg-badge";
    if (liveStatus.busy) {
      badgeEl.classList.add("running");
      buttonEl.title = `${label}（执行中：${liveStatus.current_stage_label || liveStatus.pipeline || ""}）`;
    } else if (liveStatus.status === "error") {
      badgeEl.classList.add("error");
      buttonEl.title = `${label}（最近一次执行失败）`;
    } else if (liveStatus.status === "done") {
      badgeEl.classList.add("done");
      buttonEl.title = `${label}（就绪）`;
    } else {
      buttonEl.title = `${label}（点击打开实时执行流程图）`;
    }
  }

  function closeModal(): void {
    if (modalBackdrop) {
      modalBackdrop.remove();
      modalBackdrop = null;
    }
  }

  function openRightDock(): boolean {
    closeModal();
    if (ctx.sidebarRight?.openTab) {
      ctx.sidebarRight.openTab("browser", {
        title: label,
        params: { url: `${daemonUrl}/ui?embedded=dock`, title: label },
      });
      return true;
    }
    // Fallback to modal if host profile does not expose ui-sidebar-right
    openModal();
    return false;
  }

  function openModal(): void {
    if (typeof document === "undefined") return;
    ensureModalStyles();
    if (modalBackdrop) return;

    const backdrop = document.createElement("div");
    backdrop.className = "dsh-mg-backdrop";
    backdrop.addEventListener("click", (ev) => {
      if (ev.target === backdrop) closeModal();
    });

    const modal = document.createElement("div");
    modal.className = "dsh-mg-modal";

    const bar = document.createElement("div");
    bar.className = "dsh-mg-modal-bar";
    bar.innerHTML = `<span>dsh-memgraph · 实时执行流程监控</span>`;

    const actions = document.createElement("div");
    actions.className = "dsh-mg-modal-actions";

    if (ctx.sidebarRight?.openTab) {
      const dockBtn = document.createElement("button");
      dockBtn.className = "dsh-mg-modal-btn";
      dockBtn.textContent = "停靠右侧栏";
      dockBtn.addEventListener("click", () => openRightDock());
      actions.appendChild(dockBtn);
    }

    const closeBtn = document.createElement("button");
    closeBtn.className = "dsh-mg-modal-btn";
    closeBtn.textContent = "关闭 (ESC)";
    closeBtn.addEventListener("click", () => closeModal());
    actions.appendChild(closeBtn);

    bar.appendChild(actions);

    const iframe = document.createElement("iframe");
    iframe.className = "dsh-mg-iframe";
    iframe.src = `${daemonUrl}/ui?embedded=modal`;
    iframe.setAttribute("sandbox", "allow-scripts allow-same-origin allow-forms");

    modal.appendChild(bar);
    modal.appendChild(iframe);
    backdrop.appendChild(modal);
    document.body.appendChild(backdrop);
    modalBackdrop = backdrop;
  }

  function openDefaultView(): void {
    if (defaultMode === "dock") {
      openRightDock();
    } else {
      openModal();
    }
  }

  function createSidebarButton(): HTMLButtonElement {
    ensureModalStyles();
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "dsh-mg-sidebar-btn";
    btn.innerHTML = `${GRAPH_ICON_SVG}<span>${label}</span>`;
    const badge = document.createElement("span");
    badge.className = "dsh-mg-badge";
    btn.appendChild(badge);
    btn.addEventListener("click", openDefaultView);
    buttonEl = btn;
    badgeEl = badge;
    updateBadgeVisual();
    return btn;
  }

  // Subscribe to Daemon SSE to drive the live left-sidebar badge
  if (typeof EventSource !== "undefined") {
    eventSource = new EventSource(`${daemonUrl}/events`);
    eventSource.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.event === "snapshot" && msg.status) {
          liveStatus = msg.status;
        } else if (msg.event === "run_started" && msg.run) {
          liveStatus = {
            busy: true,
            status: "running",
            pipeline: msg.run.pipeline,
            current_stage_label: msg.run.title,
          };
        } else if (msg.event === "stage_updated" && msg.stage) {
          liveStatus = {
            busy: msg.stage.state === "running",
            status: msg.stage.state === "error" ? "error" : "running",
            pipeline: msg.pipeline || liveStatus.pipeline,
            current_stage_label: msg.stage.label,
          };
        } else if (msg.event === "run_finished" && msg.run) {
          liveStatus = {
            busy: false,
            status: msg.run.status || "done",
            pipeline: msg.run.pipeline,
            current_stage_label: null,
          };
        }
        updateBadgeVisual();
      } catch {
        // ignore malformed frames
      }
    };
  }

  // Bridge postMessage toggle requests originating from inside /ui iframe
  const onMessage = (ev: MessageEvent) => {
    if (ev.data && ev.data.type === "dsh-memgraph:toggle-dock") {
      if (ev.data.current === "dock") {
        openModal();
      } else {
        openRightDock();
      }
    }
  };
  const onKeyDown = (ev: KeyboardEvent) => {
    if (ev.key === "Escape" && modalBackdrop) {
      closeModal();
    }
  };
  if (typeof window !== "undefined") {
    window.addEventListener("message", onMessage);
    window.addEventListener("keydown", onKeyDown);
  }

  // Register custom right-sidebar tab definition (fallback when ui-sidebar-browser is absent)
  const disposeTab = ctx.sidebarRightTabs?.register?.("memgraph-flow", {
    id: "memgraph-flow",
    title: label,
    icon: GRAPH_ICON_SVG,
    render: () => {
      const iframe = document.createElement("iframe");
      iframe.className = "dsh-mg-iframe";
      iframe.src = `${daemonUrl}/ui?embedded=dock`;
      return iframe;
    },
  });

  // Register button into DSH left-sidebar panel list slot
  const slotRegistry = ctx.uiSlots || ctx.slots;
  const disposeSlot = slotRegistry?.register?.(sidebarSlot, {
    id: "dsh-memgraph-flow-trigger",
    label,
    icon: GRAPH_ICON_SVG,
    order: 80,
    onClick: openDefaultView,
    render: createSidebarButton,
  });

  ctx.on?.("dispose", () => {
    closeModal();
    eventSource?.close();
    eventSource = null;
    if (typeof window !== "undefined") {
      window.removeEventListener("message", onMessage);
      window.removeEventListener("keydown", onKeyDown);
    }
    if (typeof disposeSlot === "function") disposeSlot();
    if (typeof disposeTab === "function") disposeTab();
  });
}

export default { name, apply };
