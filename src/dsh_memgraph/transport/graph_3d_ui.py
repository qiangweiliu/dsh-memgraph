"""L5B: 100% Offline, Zero-CDN Cyber-Grid 3D Knowledge Graph Sub-page
(Supersampled HiDPI Canvas2D + Vertical Holo Drop-Pillars + Native ClearType Chamfered Holo Cards)."""

from __future__ import annotations


GRAPH_3D_CSS = r"""
  /* Sub-page View Switcher & Dual-Pane Shell */
  .view-tabs {
    display: inline-flex; align-items: center; gap: 3px; padding: 3px;
    border-radius: 10px; background: var(--bg-track); border: 1px solid var(--hairline);
  }
  .view-tab {
    display: inline-flex; align-items: center; gap: 6px;
    padding: 5px 12px; border-radius: 7px; border: 1px solid transparent;
    background: transparent; color: var(--text-secondary);
    cursor: pointer; font-size: 12px; font-weight: 500; transition: all 0.2s ease;
    white-space: nowrap;
  }
  .view-tab:hover { color: var(--text-primary); }
  .view-tab.active {
    background: var(--accent-soft); border-color: var(--accent-border);
    color: var(--accent); font-weight: 600; box-shadow: 0 0 12px var(--accent-glow);
  }
  .view-tab-badge {
    font-size: 10px; padding: 1px 6px; border-radius: 999px;
    background: rgba(255,255,255,0.08); color: var(--text-secondary);
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  .view-tab.active .view-tab-badge {
    background: rgba(var(--accent-rgb), 0.22); color: var(--accent);
  }

  .main.view-hidden, .graph3d-pane.view-hidden { display: none !important; }

  /* 3D Relationship Graph Sub-Page (Cyber Spatial Grid + Chamfered Holo Cards) */
  .graph3d-pane {
    display: grid; grid-template-columns: 1fr 330px;
    flex: 1 1 0%; min-height: 0; overflow: hidden;
  }
  @media (max-width: 900px) {
    .graph3d-pane { grid-template-columns: 1fr; grid-template-rows: minmax(0, 1fr) minmax(0, 42vh); }
    .g3d-stage { border-right: none; border-bottom: 1px solid var(--hairline); }
  }

  .g3d-stage {
    position: relative; min-height: 0; min-width: 0; overflow: hidden;
    background: #0d0e12;
    border-right: 1px solid var(--hairline);
    user-select: none;
  }
  #graph3dCanvas {
    position: absolute; inset: 0; width: 100%; height: 100%;
    display: block; cursor: grab; z-index: 1;
  }
  #graph3dCanvas.dragging { cursor: grabbing; }
  #graph3dCanvas.hovering { cursor: pointer; }

  /* Sci-Fi Frame Corner Brackets */
  .g3d-corner {
    position: absolute; width: 13px; height: 13px; pointer-events: none; z-index: 5;
    border-color: rgba(91, 155, 255, 0.45);
  }
  .g3d-corner.tl { top: 8px; left: 8px; border-top: 1.5px solid; border-left: 1.5px solid; }
  .g3d-corner.tr { top: 8px; right: 8px; border-top: 1.5px solid; border-right: 1.5px solid; }
  .g3d-corner.bl { bottom: 8px; left: 8px; border-bottom: 1.5px solid; border-left: 1.5px solid; }
  .g3d-corner.br { bottom: 8px; right: 8px; border-bottom: 1.5px solid; border-right: 1.5px solid; }

  /* Native ClearType DOM Projection Layer (Three.js CSS2DRenderer Pattern) */
  .g3d-dom-layer {
    position: absolute; inset: 0; overflow: hidden; pointer-events: none; z-index: 2;
  }
  .g3d-holo-card {
    position: absolute; left: 0; top: 0;
    display: inline-flex; flex-direction: column; gap: 2px;
    padding: 5px 10px 6px 9px;
    background: rgba(15, 18, 26, 0.88);
    border: 1px solid rgba(91, 155, 255, 0.34);
    border-left-width: 2.5px;
    clip-path: polygon(0 0, calc(100% - 8px) 0, 100% 8px, 100% 100%, 8px 100%, 0 calc(100% - 8px));
    box-shadow: 0 6px 20px rgba(0, 0, 0, 0.68);
    white-space: nowrap; pointer-events: auto; cursor: pointer;
    transition: background 0.16s ease, box-shadow 0.16s ease;
    will-change: transform, opacity;
  }
  .g3d-holo-card:hover {
    background: rgba(20, 26, 38, 0.95);
    box-shadow: 0 0 14px rgba(91, 155, 255, 0.24), 0 8px 22px rgba(0, 0, 0, 0.76);
  }
  .g3d-holo-card.active {
    background: rgba(20, 28, 44, 0.96);
    box-shadow: 0 0 20px rgba(91, 155, 255, 0.32), 0 8px 24px rgba(0, 0, 0, 0.82);
  }
  .g3d-holo-card.matched {
    box-shadow: 0 0 18px rgba(66, 217, 168, 0.38), 0 8px 22px rgba(0, 0, 0, 0.78);
  }
  .g3d-holo-top { display: flex; align-items: center; gap: 6px; }
  .g3d-holo-code {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 9px; font-weight: 700; letter-spacing: 0.06em;
  }
  .g3d-holo-title {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    font-size: 12px; font-weight: 600; color: #f8fafc; line-height: 1.2;
    max-width: 175px; overflow: hidden; text-overflow: ellipsis;
  }
  .g3d-holo-sub {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 9.5px; color: rgba(186, 204, 232, 0.56); line-height: 1.15;
    max-width: 185px; overflow: hidden; text-overflow: ellipsis;
  }

  .g3d-sat-label {
    position: absolute; left: 0; top: 0;
    display: inline-flex; align-items: center; gap: 4px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    font-size: 11px; font-weight: 500; color: rgba(232, 240, 255, 0.88);
    white-space: nowrap; pointer-events: none;
    text-shadow: 0 1px 2px rgba(0, 0, 0, 0.96);
    will-change: transform, opacity;
  }
  .g3d-sat-tag {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 8.5px; font-weight: 700; padding: 0.5px 3.5px; border-radius: 3px;
    border: 1px solid currentColor; line-height: 1.1;
  }

  /* Floating Frosted-Charcoal HUD Overlays */
  .g3d-hud-top {
    position: absolute; top: 14px; left: 14px; right: 14px; z-index: 6;
    display: flex; align-items: flex-start; justify-content: space-between; gap: 10px;
    pointer-events: none;
  }
  .g3d-hud-panel {
    pointer-events: auto;
    background: rgba(16, 18, 24, 0.86);
    backdrop-filter: blur(10px);
    -webkit-backdrop-filter: blur(10px);
    border: 1px solid rgba(91, 155, 255, 0.2);
    border-radius: 10px;
    padding: 9px 11px;
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.48);
  }
  .g3d-controls-panel {
    display: flex; flex-direction: column; gap: 8px; max-width: 540px;
  }
  .g3d-top-row {
    display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  }
  .g3d-search-wrap { position: relative; flex: 1 1 180px; min-width: 150px; }
  .g3d-search-wrap input {
    padding: 6px 26px 6px 10px; font-size: 12px; border-radius: 8px;
    background: rgba(12, 14, 19, 0.92);
  }
  .g3d-search-clear {
    position: absolute; right: 6px; top: 50%; transform: translateY(-50%);
    background: transparent; border: none; color: var(--text-muted);
    cursor: pointer; font-size: 12px; padding: 2px 4px; display: none;
  }
  .g3d-search-clear.show { display: block; }
  .g3d-search-clear:hover { color: var(--text-primary); }

  .g3d-scope-seg {
    display: inline-flex; gap: 2px; padding: 2px; border-radius: 8px;
    background: var(--bg-input); border: 1px solid var(--hairline);
  }
  .g3d-scope-btn {
    padding: 4px 9px; border-radius: 6px; border: 1px solid transparent;
    background: transparent; color: var(--text-secondary);
    cursor: pointer; font-size: 11px; font-weight: 500; transition: all 0.18s;
  }
  .g3d-scope-btn:hover { color: var(--text-primary); }
  .g3d-scope-btn.active {
    background: var(--accent-soft); border-color: var(--accent-border);
    color: var(--accent); font-weight: 600;
  }

  .g3d-type-chips { display: flex; flex-wrap: wrap; gap: 5px; }
  .g3d-chip {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 3px 8px; border-radius: 999px;
    background: rgba(255, 255, 255, 0.04); border: 1px solid var(--hairline);
    color: var(--text-secondary); font-size: 11px; cursor: pointer;
    transition: all 0.18s ease;
  }
  .g3d-chip:hover { border-color: var(--hairline-strong); color: var(--text-primary); }
  .g3d-chip.active {
    background: rgba(255, 255, 255, 0.09); border-color: rgba(255, 255, 255, 0.24);
    color: var(--text-primary);
  }
  .g3d-chip.dimmed { opacity: 0.36; }
  .g3d-chip-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
  .g3d-chip-cnt {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 10px; color: var(--text-muted);
  }

  .g3d-right-hud {
    display: flex; flex-direction: column; align-items: flex-end; gap: 6px;
  }
  .g3d-stats-pill {
    display: inline-flex; align-items: center; gap: 9px;
    padding: 6px 11px; font-size: 11.5px; color: var(--text-secondary);
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    white-space: nowrap;
  }
  .g3d-stats-pill strong { color: var(--accent); font-weight: 600; }
  .g3d-telemetry {
    pointer-events: none; text-align: right;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 10px; line-height: 1.45; color: rgba(148, 178, 220, 0.62);
    padding-right: 4px;
  }
  .g3d-telemetry strong { color: #5b9bff; font-weight: 600; }

  .g3d-hud-bottom {
    position: absolute; left: 14px; right: 14px; bottom: 14px; z-index: 6;
    display: flex; align-items: flex-end; justify-content: space-between; gap: 10px;
    pointer-events: none; flex-wrap: wrap;
  }
  .g3d-toolbar {
    display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap;
    padding: 7px 10px;
  }
  .g3d-tool-btn {
    padding: 4px 9px; border-radius: 7px; border: 1px solid var(--hairline-strong);
    background: var(--bg-track); color: var(--text-secondary); cursor: pointer;
    font-size: 11px; font-weight: 500; transition: all 0.18s;
  }
  .g3d-tool-btn:hover { color: var(--text-primary); border-color: var(--accent-border); }
  .g3d-tool-btn.active {
    background: var(--accent-soft); border-color: var(--accent-border);
    color: var(--accent); font-weight: 600;
  }
  .g3d-tool-btn.warn.active {
    background: rgba(244, 91, 105, 0.16); border-color: rgba(244, 91, 105, 0.56);
    color: #fda4af;
  }

  .g3d-hint {
    pointer-events: none;
    background: rgba(16, 18, 24, 0.76); border: 1px solid rgba(91, 155, 255, 0.16);
    border-radius: 8px; padding: 6px 10px; font-size: 10.5px; color: rgba(164, 188, 222, 0.62);
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }

  .g3d-tooltip {
    position: absolute; z-index: 8; pointer-events: none; display: none;
    max-width: 290px; padding: 8px 10px; border-radius: 8px;
    background: rgba(14, 17, 24, 0.95); border: 1px solid rgba(91, 155, 255, 0.36);
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.65);
  }
  .g3d-tooltip-head { display: flex; align-items: center; gap: 6px; font-size: 11px; color: var(--text-secondary); }
  .g3d-tooltip-title { font-size: 12.5px; font-weight: 600; color: var(--text-primary); margin-top: 3px; word-break: break-word; }
  .g3d-tooltip-meta { font-size: 10.5px; color: var(--text-muted); margin-top: 3px; word-break: break-all; }

  .g3d-empty {
    position: absolute; inset: 0; z-index: 7; display: none;
    flex-direction: column; align-items: center; justify-content: center; gap: 10px;
    color: var(--text-secondary); text-align: center; padding: 24px;
  }
  .g3d-empty.show { display: flex; }

  /* Right Inspector Panel inside 3D Sub-Page */
  .g3d-side {
    display: flex; flex-direction: column; min-height: 0; overflow: hidden;
    background: var(--bg-surface);
  }
  .g3d-side-scroll { flex: 1 1 0%; min-height: 0; overflow-y: auto; }
  .g3d-badge-row { display: flex; flex-wrap: wrap; gap: 5px; margin-bottom: 8px; }
  .g3d-pill {
    display: inline-flex; align-items: center; gap: 5px;
    font-size: 10.5px; font-weight: 600; padding: 2px 8px; border-radius: 999px;
    background: rgba(255,255,255,0.06); border: 1px solid var(--hairline-strong);
    color: var(--text-secondary);
  }
  .g3d-node-title {
    font-size: 14px; font-weight: 600; color: var(--text-primary);
    line-height: 1.4; word-break: break-word; margin-bottom: 8px;
  }
  .g3d-node-summary {
    font-size: 12px; color: var(--text-secondary); line-height: 1.55;
    background: var(--bg-track); border: 1px solid var(--hairline);
    border-radius: 9px; padding: 9px 10px; word-break: break-word;
  }
  .g3d-callout {
    margin-top: 9px; padding: 8px 10px; border-radius: 9px;
    font-size: 11.5px; line-height: 1.45;
  }
  .g3d-callout.pitfall {
    background: rgba(244, 91, 105, 0.09); border: 1px solid rgba(244, 91, 105, 0.32);
    color: #fecdd3;
  }
  .g3d-callout.steps {
    background: rgba(91, 155, 255, 0.09); border: 1px solid rgba(91, 155, 255, 0.3);
    color: rgba(255, 255, 255, 0.84);
  }
  .g3d-callout-title { font-size: 10.5px; font-weight: 600; opacity: 0.85; margin-bottom: 4px; }
  .g3d-callout ul { margin: 0; padding-left: 16px; }
  .g3d-callout li { margin: 2px 0; }

  .g3d-neighbor-list, .g3d-hub-list { display: flex; flex-direction: column; gap: 6px; }
  .g3d-neighbor-item {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 7px 9px; border-radius: 8px; background: var(--bg-track);
    border: 1px solid transparent; cursor: pointer; transition: all 0.16s;
  }
  .g3d-neighbor-item:hover { border-color: var(--accent-border); background: var(--accent-soft); }
  .g3d-neighbor-left { display: flex; align-items: center; gap: 7px; min-width: 0; }
  .g3d-neighbor-name {
    font-size: 12px; color: var(--text-primary); white-space: nowrap;
    overflow: hidden; text-overflow: ellipsis;
  }
  .g3d-rel-tag {
    font-size: 10px; padding: 1px 6px; border-radius: 5px; flex-shrink: 0;
    background: rgba(255,255,255,0.06); color: var(--text-muted);
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  .g3d-rel-tag.invalid {
    background: rgba(244, 91, 105, 0.16); color: #fda4af;
    border: 1px solid rgba(244, 91, 105, 0.42);
  }

  .g3d-bar-row { margin-bottom: 7px; }
  .g3d-bar-top { display: flex; justify-content: space-between; font-size: 11px; color: var(--text-secondary); margin-bottom: 3px; }
  .g3d-bar-track { height: 5px; border-radius: 999px; background: rgba(255,255,255,0.06); overflow: hidden; }
  .g3d-bar-fill { height: 100%; border-radius: 999px; transition: width 0.35s ease; }

  .g3d-raw-box {
    margin-top: 8px; padding: 8px 10px; border-radius: 8px;
    background: var(--bg-input); border: 1px solid var(--hairline);
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 11px; color: rgba(255,255,255,0.78);
    max-height: 180px; overflow: auto; white-space: pre-wrap; word-break: break-word;
  }
"""


GRAPH_3D_HTML = r"""
  <div id="graph3dPane" class="graph3d-pane view-hidden" aria-label="3D 关系图谱空间视图">
    <section id="g3dStage" class="g3d-stage">
      <span class="g3d-corner tl"></span>
      <span class="g3d-corner tr"></span>
      <span class="g3d-corner bl"></span>
      <span class="g3d-corner br"></span>

      <canvas id="graph3dCanvas"></canvas>
      <div id="g3dDomLayer" class="g3d-dom-layer"></div>

      <div class="g3d-hud-top">
        <div class="g3d-hud-panel g3d-controls-panel">
          <div class="g3d-top-row">
            <div class="g3d-search-wrap">
              <input id="g3dSearch" type="text" placeholder="搜索节点、项目、日期、实体…" />
              <button id="g3dSearchClear" class="g3d-search-clear" type="button" title="清除搜索">✕</button>
            </div>
            <div class="g3d-scope-seg" id="g3dScopeGroup">
              <button class="g3d-scope-btn active" type="button" data-scope="">全部</button>
              <button class="g3d-scope-btn" type="button" data-scope="global">全局</button>
              <button class="g3d-scope-btn" type="button" data-scope="local">局部</button>
            </div>
          </div>
          <div id="g3dTypeChips" class="g3d-type-chips"></div>
        </div>

        <div class="g3d-right-hud">
          <div class="g3d-hud-panel g3d-stats-pill" id="g3dStatsPill">
            <span>节点 <strong id="g3dNodeCount">0</strong></span>
            <span>关系 <strong id="g3dEdgeCount">0</strong></span>
          </div>
          <div class="g3d-telemetry">
            <div>SYS // <strong>HOLO-GRID 3D</strong></div>
            <div id="g3dHudCoords">YAW 032° · PITCH 19°</div>
            <div id="g3dHudLock">LOCK // FREE ORBIT</div>
          </div>
        </div>
      </div>

      <div id="g3dTooltip" class="g3d-tooltip"></div>

      <div id="g3dEmpty" class="g3d-empty">
        <div style="font-size:14px;font-weight:600;color:var(--text-primary);">当前筛选条件下暂无图谱节点</div>
        <div style="font-size:12px;color:var(--text-muted);">可点击右侧「刷新图谱」或先在执行流程页触发一次「同步记忆」生成图谱。</div>
        <button id="g3dEmptySyncBtn" class="btn accent" type="button">立即同步记忆</button>
      </div>

      <div class="g3d-hud-bottom">
        <div class="g3d-hud-panel g3d-toolbar">
          <button id="g3dRotateBtn" class="g3d-tool-btn active" type="button">自动旋转</button>
          <button id="g3dLabelBtn" class="g3d-tool-btn active" type="button">全息卡片</button>
          <button id="g3dPillarBtn" class="g3d-tool-btn active" type="button">定位光柱</button>
          <button id="g3dInvalidBtn" class="g3d-tool-btn warn" type="button">显示失效边</button>
          <button id="g3dResetCamBtn" class="g3d-tool-btn" type="button">重置视角</button>
          <button id="g3dRelayoutBtn" class="g3d-tool-btn" type="button">重新布局</button>
          <button id="g3dRefreshBtn" class="g3d-tool-btn" type="button">刷新图谱</button>
        </div>
        <div class="g3d-hint">DRAG ORBIT · WHEEL ZOOM · RIGHT/SHIFT PAN · CLICK LOCK · DBLCLICK FLY</div>
      </div>
    </section>

    <aside class="g3d-side">
      <div class="g3d-side-scroll" id="g3dInspectorScroll">
        <div id="g3dOverviewBox">
          <div class="card">
            <div class="section-label">
              <span>3D 关系图谱总览</span>
              <span id="g3dScopeTag" style="color:var(--accent);font-size:11px;">ALL</span>
            </div>
            <div style="display:grid;grid-template-columns:repeat(2,1fr);gap:6px;margin-bottom:12px;">
              <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.07);border-radius:8px;padding:8px 10px;">
                <div style="font-size:10px;color:var(--text-muted);">图谱节点</div>
                <div id="g3dOvNodes" style="font-size:16px;font-weight:700;color:var(--accent);margin-top:2px;">0</div>
              </div>
              <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.07);border-radius:8px;padding:8px 10px;">
                <div style="font-size:10px;color:var(--text-muted);">关系连线</div>
                <div id="g3dOvEdges" style="font-size:16px;font-weight:700;color:#42d9a8;margin-top:2px;">0</div>
              </div>
              <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.07);border-radius:8px;padding:8px 10px;">
                <div style="font-size:10px;color:var(--text-muted);">全局关系节点</div>
                <div id="g3dOvGlobal" style="font-size:13px;font-weight:600;color:#b67dff;margin-top:2px;">0</div>
              </div>
              <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.07);border-radius:8px;padding:8px 10px;">
                <div style="font-size:10px;color:var(--text-muted);">局部项目节点</div>
                <div id="g3dOvLocal" style="font-size:13px;font-weight:600;color:#38bdf8;margin-top:2px;">0</div>
              </div>
            </div>
            <div id="g3dTypeBars"></div>
          </div>

          <div class="card" style="border-bottom:none;">
            <div class="section-label">
              <span>核心枢纽节点（点击飞至节点）</span>
              <span style="color:var(--text-muted);font-size:11px;">按关联度</span>
            </div>
            <div id="g3dHubList" class="g3d-hub-list"></div>
          </div>
        </div>

        <div id="g3dDetailBox" style="display:none;">
          <div class="card">
            <div class="section-label">
              <span>节点详情检视</span>
              <button id="g3dClearSelBtn" class="btn" type="button" style="padding:2px 8px;font-size:11px;">返回总览</button>
            </div>
            <div id="g3dDetailBadges" class="g3d-badge-row"></div>
            <div id="g3dDetailTitle" class="g3d-node-title"></div>
            <div id="g3dDetailSummary" class="g3d-node-summary"></div>
            <div id="g3dDetailExtras"></div>
            <div id="g3dDetailActions" class="action-row" style="margin-top:10px;"></div>
            <div id="g3dRawDetailWrap" style="display:none;"></div>
          </div>

          <div class="card" style="border-bottom:none;">
            <div class="section-label">
              <span>一跳关联关系</span>
              <span id="g3dNeighborCount" style="color:var(--text-muted);font-size:11px;">0</span>
            </div>
            <div id="g3dNeighborList" class="g3d-neighbor-list"></div>
          </div>
        </div>
      </div>

      <div class="side-footer">
        <span class="side-footer-left">
          <span class="dot live"></span>
          <span id="g3dFooterStatus">HOLO-GRID 3D 就绪 · 纯离线渲染</span>
        </span>
        <span style="color:var(--accent);font-weight:600;font-size:11px;">3D HOLO</span>
      </div>
    </aside>
  </div>
"""


GRAPH_3D_JS = r"""
/* ============================================================================
 * Scheme 3: 100% Offline Cyber Spatial Grid + Vertical Holo Drop-Pillars
 *           + Supersampled HiDPI Neon Conduits + Native ClearType Chamfered Cards
 * ============================================================================ */
const G3D_TYPE_META = {
  project:   { label: "项目",   code: "PRJ", color: "#5b9bff", rgb: "91,155,255",  radius: 9.5, order: 1 },
  event:     { label: "事件",   code: "EVT", color: "#42d9a8", rgb: "66,217,168",  radius: 7.2, order: 2 },
  day:       { label: "日期",   code: "DAY", color: "#f5b041", rgb: "245,176,65",  radius: 7.8, order: 3 },
  community: { label: "社区",   code: "CLU", color: "#b67dff", rgb: "182,125,255", radius: 9.2, order: 4 },
  directory: { label: "目录",   code: "DIR", color: "#38bdf8", rgb: "56,189,248",  radius: 5.8, order: 5 },
  entity:    { label: "实体",   code: "ENT", color: "#f472b6", rgb: "244,114,182", radius: 5.2, order: 6 },
  workspace: { label: "工作区", code: "WSP", color: "#e2e8f0", rgb: "226,232,240", radius: 9.8, order: 7 }
};

const G3D_EDGE_LABELS = {
  PARENT_OF: "父子目录",
  BELONGS_TO: "归属项目",
  OCCURRED_ON: "发生日期",
  INVOLVES_DIR: "涉及目录",
  MENTIONS: "提及实体",
  FACT_CLAIM: "事实主张",
  RELATES_TO: "语义关联",
  IN_COMMUNITY: "所属社区"
};

const G3D_ORIGIN_LABELS = {
  user_fact: "用户真实记录",
  workspace_activity: "工作区提交",
  tool_log: "工具实测",
  agent_output: "助手输出"
};

const g3dState = {
  active: false,
  loadedOnce: false,
  loading: false,
  scope: "",
  includeInvalidated: false,
  showLabels: true,
  showPillars: true,
  autoRotate: true,
  searchQuery: "",
  enabledTypes: new Set(Object.keys(G3D_TYPE_META)),

  rawNodes: [],
  rawEdges: [],
  stats: null,

  nodes: [],
  edges: [],
  nodeById: new Map(),
  adjMap: new Map(),
  domPool: new Map(),
  cardNodeIds: new Set(),

  selectedId: null,
  hoveredId: null,
  matchedIds: new Set(),

  // 3D physics
  alpha: 0,
  pulsePhase: 0,
  floorY: 148,

  // 3D spherical camera with smooth fly-to lerp
  cam: {
    yaw: 0.52, pitch: 0.34, dist: 460, tx: 0, ty: 0, tz: 0,
    targetYaw: 0.52, targetPitch: 0.34, targetDist: 460, targetTx: 0, targetTy: 0, targetTz: 0,
    fov: 620
  },

  pointer: {
    down: false, mode: "orbit", moved: false,
    startX: 0, startY: 0, lastX: 0, lastY: 0,
    x: -9999, y: -9999
  },

  projected: [],
  rafId: null,
  canvasW: 800,
  canvasH: 600,
  dpr: 2
};

function g3dNodeColor(n) {
  if (n.type === "event") {
    if (n.source_origin === "workspace_activity") return { hex: "#38bdf8", rgb: "56,189,248" };
    if (n.source_origin === "agent_output") return { hex: "#94a3b8", rgb: "148,163,184" };
  }
  const meta = G3D_TYPE_META[n.type] || { color: "#9ca3af", rgb: "156,163,175" };
  return { hex: meta.color, rgb: meta.rgb };
}

function g3dCleanLabel(n) {
  const raw = String(n.label || n.id || "").trim();
  // Clean raw Windows/POSIX absolute paths on workspace nodes into crisp folder basenames
  if ((n.type === "workspace" || n.type === "directory") && (/^[a-zA-Z]:[\\/]/.test(raw) || raw.startsWith("/"))) {
    const parts = raw.replace(/[\\/]+$/, "").split(/[\\/]/).filter(Boolean);
    if (parts.length > 0) return parts[parts.length - 1];
  }
  return raw;
}

function g3dBuildCardSubtitle(n) {
  const bits = [];
  if (n.occurred_at) {
    bits.push(n.occurred_at.replace("T", " ").slice(5, 16));
  } else if (n.day && n.type !== "day") {
    bits.push(n.day);
  }
  if (n.type === "workspace") bits.push("WORKSPACE");
  else if (n.type === "project") bits.push(n.scope === "local" ? "LOCAL PRJ" : "PROJECT");
  else if (n.type === "day") bits.push(`${n.degree || 0} LINKS`);
  else if (n.type === "community") bits.push(`${n.degree || 0} MEMBERS`);
  else if (n.type === "event") {
    if (n.source_origin) bits.push(n.source_origin === "workspace_activity" ? "GIT" : (n.source_origin === "agent_output" ? "AGENT" : "FACT"));
  } else if (n.degree > 0) {
    bits.push(`${n.degree} LINKS`);
  }
  return bits.filter(Boolean).join(" · ");
}

function g3dHashUnit(str) {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return ((h >>> 0) % 10000) / 10000;
}

function g3dSeedPositions(nodes) {
  const days = Array.from(new Set(nodes.filter(n => n.type === "day").map(n => n.day || n.label))).sort();
  const dayIndex = new Map(days.map((d, i) => [d, i]));
  const total = Math.max(1, nodes.length);
  const compact = total <= 24;

  nodes.forEach((n, idx) => {
    const golden = idx * 2.399963229728653;
    const phi = Math.acos(1 - 2 * ((idx + 0.5) / total));
    const jitter = (g3dHashUnit(n.id) - 0.5) * (compact ? 20 : 28);

    if (n.type === "workspace") {
      const r = compact ? 105 : 42;
      n.x = Math.cos(golden) * r + jitter * 0.4;
      n.y = -28 + jitter * 0.3;
      n.z = Math.sin(golden) * r + jitter * 0.4;
    } else if (n.type === "project" || n.type === "community") {
      const r = n.type === "project" ? (compact ? 40 : 95) : 135;
      n.x = r * Math.sin(phi) * Math.cos(golden);
      n.y = -24 + r * Math.cos(phi) * 0.48;
      n.z = r * Math.sin(phi) * Math.sin(golden);
    } else if (n.type === "day") {
      const di = dayIndex.get(n.day || n.label) || 0;
      const frac = days.length > 1 ? (di / (days.length - 1)) - 0.5 : 0;
      const angle = frac * Math.PI * 1.15;
      const r = compact ? 115 : 155;
      n.x = Math.sin(angle) * r;
      n.y = -48 + frac * 34;
      n.z = Math.cos(angle) * r - 35;
    } else {
      const baseR = compact ? 118 : (n.type === "event" ? 160 : (n.type === "directory" ? 185 : 210));
      const r = baseR + jitter;
      n.x = r * Math.sin(phi) * Math.cos(golden);
      n.y = -12 + r * Math.cos(phi) * 0.58;
      n.z = r * Math.sin(phi) * Math.sin(golden);
    }
    n.vx = 0; n.vy = 0; n.vz = 0;
    const meta = G3D_TYPE_META[n.type] || { radius: 5.5 };
    const degBoost = Math.min(4.5, Math.sqrt(n.degree || 0) * 1.0);
    n.r = meta.radius + degBoost;
    n._cleanLabel = g3dCleanLabel(n);
    n._sub = g3dBuildCardSubtitle(n);
  });
}

function g3dStepPhysics(steps) {
  const nodes = g3dState.nodes;
  const edges = g3dState.edges;
  const N = nodes.length;
  if (N === 0) return;

  for (let s = 0; s < steps; s++) {
    const a = g3dState.alpha;
    if (a < 0.004) break;

    const repStrength = N <= 24 ? 2600 : (N > 180 ? 1350 : 1950);
    for (let i = 0; i < N; i++) {
      const ni = nodes[i];
      for (let j = i + 1; j < N; j++) {
        const nj = nodes[j];
        let dx = nj.x - ni.x;
        let dy = nj.y - ni.y;
        let dz = nj.z - ni.z;
        const dist2 = dx * dx + dy * dy + dz * dz + 48;
        if (dist2 > 150000) continue;
        const inv = 1 / Math.sqrt(dist2);
        const f = (repStrength * a) / dist2;
        const fx = dx * inv * f;
        const fy = dy * inv * f * 0.78;
        const fz = dz * inv * f;
        ni.vx -= fx; ni.vy -= fy; ni.vz -= fz;
        nj.vx += fx; nj.vy += fy; nj.vz += fz;
      }
    }

    for (let i = 0; i < edges.length; i++) {
      const e = edges[i];
      const ns = e._s;
      const nt = e._t;
      if (!ns || !nt) continue;
      const dx = nt.x - ns.x;
      const dy = nt.y - ns.y;
      const dz = nt.z - ns.z;
      const dist = Math.sqrt(dx * dx + dy * dy + dz * dz) || 0.001;
      const rest = N <= 24
        ? 112
        : ((e.type === "PARENT_OF" || e.type === "BELONGS_TO") ? 64
          : (e.type === "OCCURRED_ON" || e.type === "IN_COMMUNITY") ? 84
          : 98);
      const k = (e.is_invalidated ? 0.012 : 0.036) * a;
      const force = (dist - rest) * k;
      const fx = (dx / dist) * force;
      const fy = (dy / dist) * force;
      const fz = (dz / dist) * force;
      ns.vx += fx; ns.vy += fy; ns.vz += fz;
      nt.vx -= fx; nt.vy -= fy; nt.vz -= fz;
    }

    const grav = 0.012 * a;
    for (let i = 0; i < N; i++) {
      const n = nodes[i];
      n.vx = (n.vx - n.x * grav) * 0.82;
      // Slight upward bias so floating nodes sit cleanly above the cyber floor grid
      n.vy = (n.vy - (n.y + 18) * grav * 1.15) * 0.82;
      n.vz = (n.vz - n.z * grav) * 0.82;
      const sp = Math.sqrt(n.vx * n.vx + n.vy * n.vy + n.vz * n.vz);
      if (sp > 20) {
        const sc = 20 / sp;
        n.vx *= sc; n.vy *= sc; n.vz *= sc;
      }
      n.x += n.vx; n.y += n.vy; n.z += n.vz;
    }

    g3dState.alpha *= 0.985;
  }

  // Keep the cyber floor grid gracefully anchored beneath the lowest node
  let maxY = 80;
  for (let i = 0; i < N; i++) {
    if (nodes[i].y > maxY) maxY = nodes[i].y;
  }
  g3dState.floorY = Math.min(220, Math.max(118, maxY + 52));
}

function g3dSyncDomPool() {
  const layer = document.getElementById("g3dDomLayer");
  if (!layer) return;
  layer.innerHTML = "";
  g3dState.domPool.clear();
  g3dState.cardNodeIds.clear();

  const N = g3dState.nodes.length;
  const sparseAllCards = N <= 24;

  // Choose primary nodes rendered as chamfered holo data cards (capped cleanly for dense graphs)
  const ranked = g3dState.nodes.slice().sort((a, b) => {
    const pA = ["project", "workspace", "community", "day", "event"].includes(a.type) ? 1 : 0;
    const pB = ["project", "workspace", "community", "day", "event"].includes(b.type) ? 1 : 0;
    if (pA !== pB) return pB - pA;
    return (b.degree || 0) - (a.degree || 0);
  });
  const cardBudget = sparseAllCards ? N : 28;
  ranked.forEach((n, idx) => {
    if (sparseAllCards || idx < cardBudget || ["project", "workspace", "community"].includes(n.type)) {
      g3dState.cardNodeIds.add(n.id);
    }
  });

  g3dState.nodes.forEach(n => {
    const col = g3dNodeColor(n);
    const meta = G3D_TYPE_META[n.type] || { code: "NOD" };
    const isCard = g3dState.cardNodeIds.has(n.id);
    const el = document.createElement("div");
    el.style.display = "none";

    if (isCard) {
      el.className = "g3d-holo-card";
      el.style.borderLeftColor = col.hex;
      el.style.borderColor = `rgba(${col.rgb}, 0.36)`;
      el.innerHTML = `
        <div class="g3d-holo-top">
          <span class="g3d-holo-code" style="color:${col.hex};">${escapeHtml(meta.code)}</span>
          <span class="g3d-holo-title">${escapeHtml(n._cleanLabel)}</span>
        </div>
        ${n._sub ? `<div class="g3d-holo-sub">${escapeHtml(n._sub)}</div>` : ""}
      `;
      el.addEventListener("mouseenter", (ev) => {
        g3dState.hoveredId = n.id;
        const rect = document.getElementById("g3dStage").getBoundingClientRect();
        g3dUpdateTooltip({ node: n }, ev.clientX - rect.left, ev.clientY - rect.top);
      });
      el.addEventListener("mousemove", (ev) => {
        const rect = document.getElementById("g3dStage").getBoundingClientRect();
        g3dUpdateTooltip({ node: n }, ev.clientX - rect.left, ev.clientY - rect.top);
      });
      el.addEventListener("mouseleave", () => {
        if (g3dState.hoveredId === n.id) g3dState.hoveredId = null;
        g3dUpdateTooltip(null);
      });
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        g3dSelectAndFocus(n.id, false);
      });
      el.addEventListener("dblclick", (ev) => {
        ev.stopPropagation();
        g3dSelectAndFocus(n.id, true);
      });
    } else {
      el.className = "g3d-sat-label";
      el.innerHTML = `<span class="g3d-sat-tag" style="color:${col.hex};background:rgba(${col.rgb},0.12);">${escapeHtml(meta.code)}</span><span>${escapeHtml(n._cleanLabel.length > 18 ? n._cleanLabel.slice(0, 17) + "…" : n._cleanLabel)}</span>`;
    }

    layer.appendChild(el);
    g3dState.domPool.set(n.id, { el, isCard, col });
  });
}

function g3dRebuildVisibleGraph(reseed) {
  const prevPos = new Map();
  if (!reseed) {
    g3dState.nodes.forEach(n => prevPos.set(n.id, { x: n.x, y: n.y, z: n.z }));
  }

  const nodes = [];
  const nodeById = new Map();
  g3dState.rawNodes.forEach(rn => {
    if (!g3dState.enabledTypes.has(rn.type)) return;
    const copy = { ...rn };
    nodes.push(copy);
    nodeById.set(copy.id, copy);
  });

  const edges = [];
  const adjMap = new Map();
  nodes.forEach(n => adjMap.set(n.id, []));

  g3dState.rawEdges.forEach(re => {
    const s = nodeById.get(re.source);
    const t = nodeById.get(re.target);
    if (!s || !t) return;
    const edgeObj = { ...re, _s: s, _t: t };
    edges.push(edgeObj);
    adjMap.get(s.id).push({ node: t, edge: edgeObj, dir: "out" });
    adjMap.get(t.id).push({ node: s, edge: edgeObj, dir: "in" });
  });

  g3dSeedPositions(nodes);
  if (!reseed && prevPos.size > 0) {
    nodes.forEach(n => {
      const old = prevPos.get(n.id);
      if (old) { n.x = old.x; n.y = old.y; n.z = old.z; }
    });
  }

  g3dState.nodes = nodes;
  g3dState.edges = edges;
  g3dState.nodeById = nodeById;
  g3dState.adjMap = adjMap;

  if (g3dState.selectedId && !nodeById.has(g3dState.selectedId)) {
    g3dState.selectedId = null;
  }

  g3dState.alpha = reseed || prevPos.size === 0 ? 1.0 : 0.35;
  if (nodes.length > 0) {
    g3dStepPhysics(reseed || prevPos.size === 0 ? 64 : 14);
  }

  g3dSyncDomPool();
  g3dApplySearchFilter(false);
  g3dUpdateHudStats();
  g3dRenderInspector();
}

function g3dApplySearchFilter(flyToFirst) {
  const q = g3dState.searchQuery.trim().toLowerCase();
  g3dState.matchedIds.clear();
  if (!q) return;
  let firstMatch = null;
  for (const n of g3dState.nodes) {
    const hay = `${n.label} ${n._cleanLabel || ""} ${n.summary || ""} ${n.day || ""} ${n.path || ""} ${(n.aliases || []).join(" ")}`.toLowerCase();
    if (hay.includes(q)) {
      g3dState.matchedIds.add(n.id);
      if (!firstMatch) firstMatch = n;
    }
  }
  if (flyToFirst && firstMatch) {
    g3dSelectAndFocus(firstMatch.id, true);
  }
}

function g3dFlyToNode(node) {
  if (!node) return;
  g3dState.cam.targetTx = node.x;
  g3dState.cam.targetTy = node.y;
  g3dState.cam.targetTz = node.z;
  g3dState.cam.targetDist = Math.min(g3dState.cam.targetDist, 320);
}

function g3dSelectAndFocus(nodeId, fly) {
  g3dState.selectedId = nodeId;
  const node = g3dState.nodeById.get(nodeId);
  if (node && fly) g3dFlyToNode(node);
  g3dRenderInspector();
}

function g3dResetCamera() {
  const N = g3dState.nodes.length;
  g3dState.cam.targetYaw = 0.52;
  g3dState.cam.targetPitch = 0.34;
  g3dState.cam.targetDist = N <= 20 ? 390 : (N <= 100 ? 470 : 540);
  g3dState.cam.targetTx = 0;
  g3dState.cam.targetTy = 0;
  g3dState.cam.targetTz = 0;
}

function g3dProjectPoint(x, y, z) {
  const cam = g3dState.cam;
  const dx = x - cam.tx;
  const dy = y - cam.ty;
  const dz = z - cam.tz;

  const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw);
  const cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);

  const x1 = dx * cy - dz * sy;
  const z1 = dx * sy + dz * cy;
  const y2 = dy * cp - z1 * sp;
  const z2 = dy * sp + z1 * cp;

  const depth = cam.dist + z2;
  if (depth < 24) return null;
  const scale = cam.fov / depth;
  return {
    sx: g3dState.canvasW * 0.5 + x1 * scale,
    sy: g3dState.canvasH * 0.5 + y2 * scale,
    depth,
    scale
  };
}

function g3dDrawReticle(ctx, sx, sy, r, hex) {
  const b = r + 7;
  const arm = Math.max(5, Math.min(9, r * 0.55));
  ctx.strokeStyle = hex;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.moveTo(sx - b, sy - b + arm); ctx.lineTo(sx - b, sy - b); ctx.lineTo(sx - b + arm, sy - b);
  ctx.moveTo(sx + b - arm, sy - b); ctx.lineTo(sx + b, sy - b); ctx.lineTo(sx + b, sy - b + arm);
  ctx.moveTo(sx - b, sy + b - arm); ctx.lineTo(sx - b, sy + b); ctx.lineTo(sx - b + arm, sy + b);
  ctx.moveTo(sx + b - arm, sy + b); ctx.lineTo(sx + b, sy + b); ctx.lineTo(sx + b, sy + b - arm);
  ctx.stroke();
}

function g3dDrawFrame() {
  const canvas = document.getElementById("graph3dCanvas");
  if (!canvas || !g3dState.active) return;
  const ctx = canvas.getContext("2d", { alpha: false });
  if (!ctx) return;

  const W = g3dState.canvasW;
  const H = g3dState.canvasH;
  const dpr = g3dState.dpr;

  const cam = g3dState.cam;
  if (g3dState.autoRotate && !g3dState.pointer.down) {
    cam.targetYaw += 0.0022;
  }
  cam.yaw += (cam.targetYaw - cam.yaw) * 0.12;
  cam.pitch += (cam.targetPitch - cam.pitch) * 0.12;
  cam.dist += (cam.targetDist - cam.dist) * 0.12;
  cam.tx += (cam.targetTx - cam.tx) * 0.12;
  cam.ty += (cam.targetTy - cam.ty) * 0.12;
  cam.tz += (cam.targetTz - cam.tz) * 0.12;

  if (g3dState.alpha >= 0.004) {
    g3dStepPhysics(1);
  }
  g3dState.pulsePhase = (g3dState.pulsePhase + 0.011) % 1;

  // Update telemetry HUD
  const coordsEl = document.getElementById("g3dHudCoords");
  if (coordsEl) {
    const yawDeg = String(((Math.round(cam.yaw * 180 / Math.PI) % 360) + 360) % 360).padStart(3, "0");
    const pitDeg = String(Math.round(cam.pitch * 180 / Math.PI)).padStart(2, "0");
    coordsEl.textContent = `YAW ${yawDeg}° · PITCH ${pitDeg}° · Z ${Math.round(cam.dist)}`;
  }
  const lockEl = document.getElementById("g3dHudLock");
  if (lockEl) {
    const fNode = g3dState.nodeById.get(g3dState.hoveredId || g3dState.selectedId);
    lockEl.textContent = fNode ? `LOCK // ${fNode._cleanLabel.slice(0, 18)}` : "LOCK // FREE ORBIT";
  }

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = "#0d0e12";
  ctx.fillRect(0, 0, W, H);

  // Subtle sci-fi ambient vignette
  const vig = ctx.createRadialGradient(W * 0.5, H * 0.48, 24, W * 0.5, H * 0.5, W * 0.62);
  vig.addColorStop(0, "rgba(66, 217, 168, 0.075)");
  vig.addColorStop(0.45, "rgba(56, 189, 248, 0.035)");
  vig.addColorStop(1, "rgba(13, 14, 18, 0)");
  ctx.fillStyle = vig;
  ctx.fillRect(0, 0, W, H);

  // 1. 3D Cyber Perspective Wireframe Floor Grid
  const floorY = g3dState.floorY;
  const gridExt = g3dState.nodes.length <= 24 ? 260 : 320;
  const gridStep = g3dState.nodes.length <= 24 ? 52 : 64;
  ctx.lineWidth = 1;
  for (let g = -gridExt; g <= gridExt; g += gridStep) {
    const isAxis = g === 0;
    ctx.strokeStyle = isAxis ? "rgba(56, 189, 248, 0.19)" : "rgba(56, 189, 248, 0.095)";
    const a1 = g3dProjectPoint(g, floorY, -gridExt);
    const a2 = g3dProjectPoint(g, floorY, gridExt);
    if (a1 && a2) { ctx.beginPath(); ctx.moveTo(a1.sx, a1.sy); ctx.lineTo(a2.sx, a2.sy); ctx.stroke(); }
    const b1 = g3dProjectPoint(-gridExt, floorY, g);
    const b2 = g3dProjectPoint(gridExt, floorY, g);
    if (b1 && b2) { ctx.beginPath(); ctx.moveTo(b1.sx, b1.sy); ctx.lineTo(b2.sx, b2.sy); ctx.stroke(); }
  }

  // 2. Project all nodes
  const projMap = new Map();
  const projectedList = [];
  for (let i = 0; i < g3dState.nodes.length; i++) {
    const n = g3dState.nodes[i];
    const p = g3dProjectPoint(n.x, n.y, n.z);
    if (!p) {
      const domRec = g3dState.domPool.get(n.id);
      if (domRec) domRec.el.style.display = "none";
      continue;
    }
    const item = { node: n, sx: p.sx, sy: p.sy, depth: p.depth, scale: p.scale, sr: Math.max(2.6, n.r * p.scale) };
    projMap.set(n.id, item);
    projectedList.push(item);
  }

  const focusId = g3dState.hoveredId || g3dState.selectedId;
  const focusNeighbors = new Set();
  if (focusId) {
    focusNeighbors.add(focusId);
    const adj = g3dState.adjMap.get(focusId) || [];
    for (let i = 0; i < adj.length; i++) focusNeighbors.add(adj[i].node.id);
  }
  const hasSearch = g3dState.searchQuery.trim().length > 0;

  // 3. Vertical Holographic Drop-Pillars anchoring floating 3D nodes onto the grid floor
  if (g3dState.showPillars) {
    for (let i = 0; i < projectedList.length; i++) {
      const item = projectedList[i];
      const n = item.node;
      const isPrimary = g3dState.cardNodeIds.has(n.id) || n.id === g3dState.selectedId || n.id === g3dState.hoveredId || (hasSearch && g3dState.matchedIds.has(n.id));
      if (!isPrimary) continue;
      const pFloor = g3dProjectPoint(n.x, floorY, n.z);
      if (!pFloor) continue;

      const col = g3dNodeColor(n);
      const inFocus = !focusId || focusNeighbors.has(n.id);
      const matchDim = hasSearch && !g3dState.matchedIds.has(n.id) && n.id !== g3dState.selectedId;
      const strong = inFocus && !matchDim;

      ctx.save();
      const lg = ctx.createLinearGradient(item.sx, item.sy, pFloor.sx, pFloor.sy);
      lg.addColorStop(0, `rgba(${col.rgb}, ${strong ? 0.34 : 0.06})`);
      lg.addColorStop(1, `rgba(${col.rgb}, ${strong ? 0.56 : 0.1})`);
      ctx.strokeStyle = lg;
      ctx.setLineDash([2, 3]);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(item.sx, item.sy);
      ctx.lineTo(pFloor.sx, pFloor.sy);
      ctx.stroke();
      ctx.setLineDash([]);

      // Anchor target ring on cyber floor
      ctx.strokeStyle = `rgba(${col.rgb}, ${strong ? 0.62 : 0.14})`;
      ctx.beginPath();
      ctx.ellipse(pFloor.sx, pFloor.sy, Math.max(2.5, 6.2 * pFloor.scale), Math.max(1.2, 2.6 * pFloor.scale), 0, 0, Math.PI * 2);
      ctx.stroke();
      ctx.fillStyle = strong ? col.hex : `rgba(${col.rgb}, 0.2)`;
      ctx.beginPath();
      ctx.arc(pFloor.sx, pFloor.sy, Math.max(1, 1.6 * pFloor.scale), 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
  }

  // 4. Draw Dual-Pass Razor-Sharp Neon Laser Edges
  const pulsePos = g3dState.pulsePhase;
  for (let i = 0; i < g3dState.edges.length; i++) {
    const e = g3dState.edges[i];
    const ps = projMap.get(e.source);
    const pt = projMap.get(e.target);
    if (!ps || !pt) continue;

    const isConnectedToFocus = focusId && (e.source === focusId || e.target === focusId);
    const isSearchEdge = hasSearch && (g3dState.matchedIds.has(e.source) || g3dState.matchedIds.has(e.target));
    const colS = g3dNodeColor(ps.node);
    const colT = g3dNodeColor(pt.node);

    const mx = (ps.sx + pt.sx) * 0.5;
    const my = (ps.sy + pt.sy) * 0.5;
    const dx = pt.sx - ps.sx, dy = pt.sy - ps.sy;
    const curve = ((i % 2 === 0 ? 1 : -1) * 0.08);
    const cx = mx - dy * curve;
    const cy = my + dx * curve;

    ctx.save();
    if (e.is_invalidated) {
      const invAlpha = isConnectedToFocus ? 0.88 : (focusId ? 0.12 : 0.45);
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = `rgba(244, 91, 105, ${invAlpha.toFixed(3)})`;
      ctx.lineWidth = isConnectedToFocus ? 1.5 : 0.9;
      ctx.beginPath();
      ctx.moveTo(ps.sx, ps.sy);
      ctx.quadraticCurveTo(cx, cy, pt.sx, pt.sy);
      ctx.stroke();
    } else {
      if (isConnectedToFocus || isSearchEdge) {
        // Pass 1: crisp neon aura
        const aura = ctx.createLinearGradient(ps.sx, ps.sy, pt.sx, pt.sy);
        aura.addColorStop(0, `rgba(${colS.rgb}, 0.22)`);
        aura.addColorStop(1, `rgba(${colT.rgb}, 0.22)`);
        ctx.strokeStyle = aura;
        ctx.lineWidth = 3.6;
        ctx.beginPath();
        ctx.moveTo(ps.sx, ps.sy);
        ctx.quadraticCurveTo(cx, cy, pt.sx, pt.sy);
        ctx.stroke();
      }
      // Pass 2: sharp bright laser core
      let a1 = 0.34, a2 = 0.24, lw = 0.85;
      if (focusId) {
        a1 = isConnectedToFocus ? 0.92 : 0.055;
        a2 = isConnectedToFocus ? 0.84 : 0.04;
        lw = isConnectedToFocus ? 1.35 : 0.65;
      } else if (hasSearch) {
        a1 = isSearchEdge ? 0.78 : 0.06;
        a2 = isSearchEdge ? 0.68 : 0.045;
        lw = isSearchEdge ? 1.25 : 0.65;
      }
      const grad = ctx.createLinearGradient(ps.sx, ps.sy, pt.sx, pt.sy);
      grad.addColorStop(0, `rgba(${colS.rgb}, ${a1})`);
      grad.addColorStop(1, `rgba(${colT.rgb}, ${a2})`);
      ctx.strokeStyle = grad;
      ctx.lineWidth = lw;
      ctx.beginPath();
      ctx.moveTo(ps.sx, ps.sy);
      ctx.quadraticCurveTo(cx, cy, pt.sx, pt.sy);
      ctx.stroke();

      // Streaming high-contrast energy packet along focused edges
      if (isConnectedToFocus) {
        const t = (pulsePos + (i * 0.19)) % 1;
        const inv = 1 - t;
        const px = inv * inv * ps.sx + 2 * inv * t * cx + t * t * pt.sx;
        const py = inv * inv * ps.sy + 2 * inv * t * cy + t * t * pt.sy;
        ctx.fillStyle = `rgba(${colT.rgb}, 0.38)`;
        ctx.beginPath(); ctx.arc(px, py, 4.4, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = "#ffffff";
        ctx.beginPath(); ctx.arc(px, py, 1.6, 0, Math.PI * 2); ctx.fill();
      }
    }
    ctx.restore();
  }

  // 5. Sort far -> near, render crisp satellite cyber-diamonds & update Native ClearType DOM Holo Cards
  projectedList.sort((a, b) => b.depth - a.depth);
  g3dState.projected = projectedList;

  for (let i = 0; i < projectedList.length; i++) {
    const item = projectedList[i];
    const n = item.node;
    const col = g3dNodeColor(n);
    const isSelected = n.id === g3dState.selectedId;
    const isHovered = n.id === g3dState.hoveredId;
    const isMatch = hasSearch && g3dState.matchedIds.has(n.id);
    const inFocus = !focusId || focusNeighbors.has(n.id);

    let alpha = Math.max(0.42, Math.min(1.0, 680 / item.depth));
    if (focusId && !inFocus) alpha = 0.16;
    else if (hasSearch && !isMatch && !isSelected) alpha = 0.16;
    if (isSelected || isHovered || isMatch) alpha = 1.0;

    const domRec = g3dState.domPool.get(n.id);
    // In dense graphs (>24 nodes) while focused on a node, collapse unrelated background cards to crisp diamonds
    const hideDimmedCard = Boolean(
      domRec && domRec.isCard && g3dState.nodes.length > 24
      && ((focusId && !inFocus) || (hasSearch && !isMatch && !isSelected))
    );
    const renderAsHoloCard = Boolean(domRec && domRec.isCard && g3dState.showLabels && !hideDimmedCard);

    // Draw crisp geometric cyber-diamond on canvas for satellite nodes (or all nodes when cards hidden)
    if (!renderAsHoloCard) {
      ctx.save();
      ctx.globalAlpha = alpha;
      const d = Math.max(3.6, item.sr * (isSelected ? 1.15 : 0.82));
      ctx.fillStyle = "#101522";
      ctx.strokeStyle = isSelected || isHovered ? "#ffffff" : col.hex;
      ctx.lineWidth = isSelected || isHovered ? 1.6 : 1.25;
      ctx.beginPath();
      ctx.moveTo(item.sx, item.sy - d);
      ctx.lineTo(item.sx + d, item.sy);
      ctx.lineTo(item.sx, item.sy + d);
      ctx.lineTo(item.sx - d, item.sy);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = col.hex;
      ctx.beginPath();
      ctx.arc(item.sx, item.sy, Math.max(1.4, d * 0.34), 0, Math.PI * 2);
      ctx.fill();

      if (isSelected || isHovered || isMatch) {
        g3dDrawReticle(ctx, item.sx, item.sy, d, col.hex);
      }
      ctx.restore();
    }

    // Update native ClearType DOM Holo Card or satellite label
    if (!domRec) continue;
    const el = domRec.el;
    if (domRec.isCard) {
      if (!renderAsHoloCard) {
        el.style.display = "none";
        continue;
      }
      el.style.display = "inline-flex";
      el.style.zIndex = String(10 + i + (isSelected || isHovered ? 300 : 0));
      el.style.opacity = alpha.toFixed(2);
      el.classList.toggle("active", isSelected || isHovered);
      el.classList.toggle("matched", isMatch);
      el.style.borderColor = (isSelected || isHovered) ? col.hex : (isMatch ? "#42d9a8" : `rgba(${col.rgb}, 0.38)`);
      el.style.borderLeftColor = col.hex;
      const cScale = Math.max(0.84, Math.min(1.06, item.scale * 0.78)).toFixed(3);
      el.style.transform = `translate3d(${Math.round(item.sx)}px, ${Math.round(item.sy)}px, 0) translate(-50%, -50%) scale(${cScale})`;
    } else {
      const showSatLbl = isSelected || isHovered || isMatch
        || (g3dState.showLabels && focusId && focusNeighbors.has(n.id))
        || (g3dState.showLabels && !focusId && (n.degree >= 4 && item.scale > 1.05 || item.scale > 1.55));
      if (!showSatLbl) {
        el.style.display = "none";
        continue;
      }
      el.style.display = "inline-flex";
      el.style.zIndex = String(10 + i + (isSelected || isHovered ? 300 : 0));
      el.style.opacity = alpha.toFixed(2);
      el.style.transform = `translate3d(${Math.round(item.sx)}px, ${Math.round(item.sy + item.sr + 8)}px, 0) translate(-50%, 0)`;
    }
  }
}

function g3dStartLoop() {
  if (g3dState.rafId !== null) return;
  const tick = () => {
    if (!g3dState.active) {
      g3dState.rafId = null;
      return;
    }
    g3dDrawFrame();
    g3dState.rafId = requestAnimationFrame(tick);
  };
  g3dState.rafId = requestAnimationFrame(tick);
}

function g3dStopLoop() {
  if (g3dState.rafId !== null) {
    cancelAnimationFrame(g3dState.rafId);
    g3dState.rafId = null;
  }
}

function g3dPickNodeAt(x, y) {
  for (let i = g3dState.projected.length - 1; i >= 0; i--) {
    const item = g3dState.projected[i];
    const hitR = Math.max(12, item.sr + 5);
    const dx = x - item.sx;
    const dy = y - item.sy;
    if (dx * dx + dy * dy <= hitR * hitR) return item;
  }
  return null;
}

function g3dUpdateTooltip(hit, x, y) {
  const tip = document.getElementById("g3dTooltip");
  if (!hit) {
    tip.style.display = "none";
    return;
  }
  const n = hit.node;
  const meta = G3D_TYPE_META[n.type] || { label: n.type, code: "NOD", color: "#9ca3af" };
  const col = g3dNodeColor(n);
  const ts = n.occurred_at ? n.occurred_at.replace("T", " ").slice(0, 16) : (n.day || "");
  tip.innerHTML = `
    <div class="g3d-tooltip-head">
      <span class="g3d-chip-dot" style="background:${col.hex};"></span>
      <span style="color:${col.hex};font-family:ui-monospace,monospace;font-weight:700;">${escapeHtml(meta.code)}</span>
      <span>${escapeHtml(meta.label)} · ${n.scope === "local" ? "局部" : "全局"}</span>
      ${ts ? `<span>· ${escapeHtml(ts)}</span>` : ""}
    </div>
    <div class="g3d-tooltip-title">${escapeHtml(n._cleanLabel || n.label)}</div>
    <div class="g3d-tooltip-meta">关联度 ${n.degree || 0}${n.path ? ` · ${escapeHtml(n.path)}` : (n.source_origin ? ` · ${escapeHtml(G3D_ORIGIN_LABELS[n.source_origin] || n.source_origin)}` : "")}</div>
  `;
  const left = Math.min(g3dState.canvasW - 300, Math.max(12, x + 16));
  const top = Math.min(g3dState.canvasH - 102, Math.max(12, y - 12));
  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;
  tip.style.display = "block";
}

function g3dResizeCanvas() {
  const stage = document.getElementById("g3dStage");
  const canvas = document.getElementById("graph3dCanvas");
  if (!stage || !canvas) return;
  const rect = stage.getBoundingClientRect();
  if (rect.width < 10 || rect.height < 10) return;
  // Supersample >= 2x DPR for razor-sharp cyber grid & neon laser conduits
  const dpr = Math.max(2, Math.min(window.devicePixelRatio || 1, 3));
  g3dState.canvasW = Math.round(rect.width);
  g3dState.canvasH = Math.round(rect.height);
  g3dState.dpr = dpr;
  canvas.width = Math.round(g3dState.canvasW * dpr);
  canvas.height = Math.round(g3dState.canvasH * dpr);
}

function g3dRenderTypeChips() {
  const container = document.getElementById("g3dTypeChips");
  if (!container) return;
  const byType = (g3dState.stats && g3dState.stats.by_type) || {};
  const types = Object.keys(G3D_TYPE_META).sort((a, b) => G3D_TYPE_META[a].order - G3D_TYPE_META[b].order);
  container.innerHTML = types.map(t => {
    const m = G3D_TYPE_META[t];
    const cnt = byType[t] || 0;
    const on = g3dState.enabledTypes.has(t);
    return `
      <button type="button" class="g3d-chip ${on ? "active" : "dimmed"}" data-type="${t}">
        <span class="g3d-chip-dot" style="background:${m.color};"></span>
        <span>${m.label}</span>
        <span class="g3d-chip-cnt">${cnt}</span>
      </button>`;
  }).join("");
  container.querySelectorAll(".g3d-chip").forEach(btn => {
    btn.addEventListener("click", () => {
      const t = btn.dataset.type;
      if (g3dState.enabledTypes.has(t)) g3dState.enabledTypes.delete(t);
      else g3dState.enabledTypes.add(t);
      g3dRenderTypeChips();
      g3dRebuildVisibleGraph(false);
    });
  });
}

function g3dUpdateHudStats() {
  document.getElementById("g3dNodeCount").textContent = String(g3dState.nodes.length);
  document.getElementById("g3dEdgeCount").textContent = String(g3dState.edges.length);
  const badge = document.getElementById("graphTabBadge");
  if (badge && g3dState.stats) {
    badge.textContent = String(g3dState.stats.total_nodes || 0);
  }
  const emptyEl = document.getElementById("g3dEmpty");
  if (emptyEl) emptyEl.classList.toggle("show", !g3dState.loading && g3dState.nodes.length === 0);
}

function g3dRenderInspector() {
  const ovBox = document.getElementById("g3dOverviewBox");
  const dtBox = document.getElementById("g3dDetailBox");
  const node = g3dState.selectedId ? g3dState.nodeById.get(g3dState.selectedId) : null;

  if (!node) {
    ovBox.style.display = "block";
    dtBox.style.display = "none";

    const st = g3dState.stats || { total_nodes: 0, total_edges: 0, by_type: {}, by_scope: {} };
    document.getElementById("g3dScopeTag").textContent = g3dState.scope ? g3dState.scope.toUpperCase() : "ALL";
    document.getElementById("g3dOvNodes").textContent = fmtNum(g3dState.nodes.length);
    document.getElementById("g3dOvEdges").textContent = fmtNum(g3dState.edges.length);
    document.getElementById("g3dOvGlobal").textContent = fmtNum((st.by_scope && st.by_scope.global) || 0);
    document.getElementById("g3dOvLocal").textContent = fmtNum((st.by_scope && st.by_scope.local) || 0);

    const barsEl = document.getElementById("g3dTypeBars");
    const maxCnt = Math.max(1, ...Object.values(st.by_type || { a: 1 }));
    const types = Object.keys(G3D_TYPE_META).sort((a, b) => G3D_TYPE_META[a].order - G3D_TYPE_META[b].order);
    barsEl.innerHTML = types.filter(t => (st.by_type && st.by_type[t]) > 0).map(t => {
      const m = G3D_TYPE_META[t];
      const cnt = st.by_type[t] || 0;
      const pct = Math.max(4, Math.round((cnt / maxCnt) * 100));
      return `
        <div class="g3d-bar-row">
          <div class="g3d-bar-top">
            <span style="display:inline-flex;align-items:center;gap:6px;">
              <span class="g3d-chip-dot" style="background:${m.color};"></span>${m.label}
            </span>
            <span>${cnt}</span>
          </div>
          <div class="g3d-bar-track"><div class="g3d-bar-fill" style="width:${pct}%;background:${m.color};"></div></div>
        </div>`;
    }).join("");

    const hubs = g3dState.nodes.slice().sort((a, b) => (b.degree || 0) - (a.degree || 0)).slice(0, 12);
    const hubEl = document.getElementById("g3dHubList");
    if (!hubs.length) {
      hubEl.innerHTML = `<div style="font-size:12px;color:var(--text-muted);">暂无可展示节点</div>`;
    } else {
      hubEl.innerHTML = hubs.map(h => {
        const col = g3dNodeColor(h);
        const m = G3D_TYPE_META[h.type] || { label: h.type };
        return `
          <div class="g3d-neighbor-item" data-nid="${escapeHtml(h.id)}">
            <div class="g3d-neighbor-left">
              <span class="g3d-chip-dot" style="background:${col.hex};"></span>
              <span class="g3d-neighbor-name" title="${escapeHtml(h.label)}">${escapeHtml(h._cleanLabel || h.label)}</span>
            </div>
            <span class="g3d-rel-tag">${escapeHtml(m.label)} · ${h.degree || 0}</span>
          </div>`;
      }).join("");
      hubEl.querySelectorAll(".g3d-neighbor-item").forEach(el => {
        el.addEventListener("click", () => g3dSelectAndFocus(el.dataset.nid, true));
      });
    }
    return;
  }

  ovBox.style.display = "none";
  dtBox.style.display = "block";

  const meta = G3D_TYPE_META[node.type] || { label: node.type, color: "#9ca3af" };
  const col = g3dNodeColor(node);
  const ts = node.occurred_at ? node.occurred_at.replace("T", " ").slice(0, 16) : (node.day || "");
  const badges = [
    `<span class="g3d-pill" style="color:${col.hex};border-color:rgba(${col.rgb},0.48);background:rgba(${col.rgb},0.14);"><span class="g3d-chip-dot" style="background:${col.hex};"></span>${escapeHtml(meta.label)}</span>`,
    `<span class="g3d-pill">${node.scope === "local" ? "LOCAL 局部" : "GLOBAL 全局"}</span>`
  ];
  if (node.source_origin) {
    badges.push(`<span class="g3d-pill">${escapeHtml(G3D_ORIGIN_LABELS[node.source_origin] || node.source_origin)}</span>`);
  }
  if (ts) badges.push(`<span class="g3d-pill">${escapeHtml(ts)}</span>`);
  document.getElementById("g3dDetailBadges").innerHTML = badges.join("");
  document.getElementById("g3dDetailTitle").textContent = node._cleanLabel || node.label || node.id;
  document.getElementById("g3dDetailSummary").textContent = node.summary || "无摘要说明";

  const extras = [];
  if (Array.isArray(node.pitfalls) && node.pitfalls.length) {
    extras.push(`<div class="g3d-callout pitfall"><div class="g3d-callout-title">踩坑 / 异常记录</div><ul>${node.pitfalls.map(p => `<li>${escapeHtml(p)}</li>`).join("")}</ul></div>`);
  }
  if (Array.isArray(node.process_steps) && node.process_steps.length) {
    extras.push(`<div class="g3d-callout steps"><div class="g3d-callout-title">关键过程与参数</div><ul>${node.process_steps.map(p => `<li>${escapeHtml(p)}</li>`).join("")}</ul></div>`);
  }
  if (Array.isArray(node.decisions) && node.decisions.length) {
    extras.push(`<div class="g3d-callout steps"><div class="g3d-callout-title">关键结论</div><ul>${node.decisions.map(p => `<li>${escapeHtml(p)}</li>`).join("")}</ul></div>`);
  }
  if (Array.isArray(node.related_paths) && node.related_paths.length) {
    extras.push(`<div style="margin-top:8px;font-size:11px;color:var(--text-muted);word-break:break-all;">关联路径：${node.related_paths.map(escapeHtml).join(" · ")}</div>`);
  }
  document.getElementById("g3dDetailExtras").innerHTML = extras.join("");

  const rawWrap = document.getElementById("g3dRawDetailWrap");
  rawWrap.style.display = "none";
  rawWrap.innerHTML = "";

  const actionsEl = document.getElementById("g3dDetailActions");
  const actionBtns = [`<button id="g3dFlyBtn" class="btn accent" type="button">飞至居中</button>`];
  if (node.type === "event") {
    actionBtns.push(`<button id="g3dHydrateBtn" class="btn" type="button">回查原文切片</button>`);
  }
  actionsEl.innerHTML = actionBtns.join("");
  document.getElementById("g3dFlyBtn").addEventListener("click", () => g3dFlyToNode(node));
  const hydBtn = document.getElementById("g3dHydrateBtn");
  if (hydBtn) {
    hydBtn.addEventListener("click", async () => {
      hydBtn.textContent = "读取中…";
      try {
        const res = await fetch(`${API_BASE}/detail?event_id=${encodeURIComponent(node.id)}&context_lines=3`);
        const data = await res.json();
        rawWrap.style.display = "block";
        const excerpts = Array.isArray(data.excerpts) ? data.excerpts : [];
        if (excerpts.length) {
          rawWrap.innerHTML = excerpts.map(ex => `<div class="g3d-raw-box"><div style="color:var(--accent);margin-bottom:4px;">${escapeHtml(ex.source_path || "")}${ex.start_line ? `:L${ex.start_line}` : ""}</div>${escapeHtml(ex.content || ex.excerpt || "")}</div>`).join("");
        } else {
          rawWrap.innerHTML = `<div class="g3d-raw-box">${escapeHtml(JSON.stringify(data, null, 2))}</div>`;
        }
      } catch (err) {
        rawWrap.style.display = "block";
        rawWrap.innerHTML = `<div class="g3d-raw-box">读取失败：${escapeHtml(err.message)}</div>`;
      } finally {
        hydBtn.textContent = "回查原文切片";
      }
    });
  }

  const adj = g3dState.adjMap.get(node.id) || [];
  document.getElementById("g3dNeighborCount").textContent = String(adj.length);
  const nbEl = document.getElementById("g3dNeighborList");
  if (!adj.length) {
    nbEl.innerHTML = `<div style="font-size:12px;color:var(--text-muted);">该节点在当前筛选视图中暂无连接边</div>`;
  } else {
    nbEl.innerHTML = adj.slice(0, 40).map(item => {
      const nb = item.node;
      const e = item.edge;
      const nbCol = g3dNodeColor(nb);
      const relTxt = e.predicate || G3D_EDGE_LABELS[e.type] || e.type;
      return `
        <div class="g3d-neighbor-item" data-nid="${escapeHtml(nb.id)}">
          <div class="g3d-neighbor-left">
            <span class="g3d-chip-dot" style="background:${nbCol.hex};"></span>
            <span class="g3d-neighbor-name" title="${escapeHtml(nb.label)}">${escapeHtml(nb._cleanLabel || nb.label)}</span>
          </div>
          <span class="g3d-rel-tag ${e.is_invalidated ? "invalid" : ""}">${e.is_invalidated ? "已失效 · " : ""}${escapeHtml(relTxt)}</span>
        </div>`;
    }).join("");
    nbEl.querySelectorAll(".g3d-neighbor-item").forEach(el => {
      el.addEventListener("click", () => g3dSelectAndFocus(el.dataset.nid, true));
    });
  }
}

async function loadGraph3dData(reseed) {
  g3dState.loading = true;
  const foot = document.getElementById("g3dFooterStatus");
  if (foot) foot.textContent = "正在加载全息图谱数据…";
  try {
    const qs = new URLSearchParams();
    if (g3dState.scope) qs.set("scope", g3dState.scope);
    if (g3dState.includeInvalidated) qs.set("include_invalidated", "1");
    qs.set("max_nodes", "320");
    const res = await fetch(`${API_BASE}/graph-data?${qs.toString()}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    g3dState.rawNodes = Array.isArray(data.nodes) ? data.nodes : [];
    g3dState.rawEdges = Array.isArray(data.edges) ? data.edges : [];
    g3dState.stats = data.stats || null;
    g3dState.loadedOnce = true;
    g3dRenderTypeChips();
    g3dRebuildVisibleGraph(reseed);
    if (reseed) g3dResetCamera();
    if (foot) foot.textContent = `HOLO-GRID 3D 就绪 · 共 ${g3dState.stats?.total_nodes ?? g3dState.nodes.length} 节点`;
  } catch (err) {
    if (foot) foot.textContent = `加载失败：${err.message}`;
  } finally {
    g3dState.loading = false;
    g3dUpdateHudStats();
  }
}

function initGraph3dBindings() {
  const canvas = document.getElementById("graph3dCanvas");
  const stage = document.getElementById("g3dStage");
  if (!canvas || !stage) return;

  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(() => g3dResizeCanvas());
    ro.observe(stage);
  }
  window.addEventListener("resize", g3dResizeCanvas);

  stage.addEventListener("contextmenu", (ev) => ev.preventDefault());

  canvas.addEventListener("mousedown", (ev) => {
    const rect = canvas.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const y = ev.clientY - rect.top;
    g3dState.pointer.down = true;
    g3dState.pointer.moved = false;
    g3dState.pointer.mode = (ev.button === 2 || ev.shiftKey) ? "pan" : "orbit";
    g3dState.pointer.startX = x;
    g3dState.pointer.startY = y;
    g3dState.pointer.lastX = x;
    g3dState.pointer.lastY = y;
    canvas.classList.add("dragging");
  });

  window.addEventListener("mousemove", (ev) => {
    if (!g3dState.active) return;
    const rect = canvas.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const y = ev.clientY - rect.top;
    g3dState.pointer.x = x;
    g3dState.pointer.y = y;

    if (g3dState.pointer.down) {
      const dx = x - g3dState.pointer.lastX;
      const dy = y - g3dState.pointer.lastY;
      g3dState.pointer.lastX = x;
      g3dState.pointer.lastY = y;
      if (Math.hypot(x - g3dState.pointer.startX, y - g3dState.pointer.startY) > 4) {
        g3dState.pointer.moved = true;
      }
      if (g3dState.pointer.mode === "pan") {
        const panScale = g3dState.cam.dist / g3dState.cam.fov;
        const cy = Math.cos(g3dState.cam.yaw), sy = Math.sin(g3dState.cam.yaw);
        g3dState.cam.targetTx -= dx * cy * panScale;
        g3dState.cam.targetTz += dx * sy * panScale;
        g3dState.cam.targetTy -= dy * panScale;
      } else {
        g3dState.cam.targetYaw += dx * 0.0075;
        g3dState.cam.targetPitch = Math.max(-1.38, Math.min(1.38, g3dState.cam.targetPitch + dy * 0.0075));
      }
      g3dUpdateTooltip(null);
      return;
    }

    if (ev.target === canvas && x >= 0 && y >= 0 && x <= g3dState.canvasW && y <= g3dState.canvasH) {
      const hit = g3dPickNodeAt(x, y);
      g3dState.hoveredId = hit ? hit.node.id : null;
      canvas.classList.toggle("hovering", Boolean(hit));
      g3dUpdateTooltip(hit, x, y);
    } else if (ev.target === canvas) {
      g3dState.hoveredId = null;
      canvas.classList.remove("hovering");
      g3dUpdateTooltip(null);
    }
  });

  window.addEventListener("mouseup", (ev) => {
    if (!g3dState.pointer.down) return;
    g3dState.pointer.down = false;
    canvas.classList.remove("dragging");
    if (!g3dState.pointer.moved && ev.button === 0 && ev.target === canvas) {
      const rect = canvas.getBoundingClientRect();
      const x = ev.clientX - rect.left;
      const y = ev.clientY - rect.top;
      const hit = g3dPickNodeAt(x, y);
      if (hit) {
        g3dSelectAndFocus(hit.node.id, false);
      } else if (x >= 0 && y >= 0 && x <= g3dState.canvasW && y <= g3dState.canvasH) {
        g3dState.selectedId = null;
        g3dRenderInspector();
      }
    }
  });

  canvas.addEventListener("dblclick", (ev) => {
    const rect = canvas.getBoundingClientRect();
    const hit = g3dPickNodeAt(ev.clientX - rect.left, ev.clientY - rect.top);
    if (hit) {
      g3dSelectAndFocus(hit.node.id, true);
    } else {
      g3dResetCamera();
    }
  });

  stage.addEventListener("wheel", (ev) => {
    if (ev.target.closest(".g3d-hud-panel")) return;
    ev.preventDefault();
    const factor = ev.deltaY > 0 ? 1.12 : 0.89;
    g3dState.cam.targetDist = Math.max(150, Math.min(1500, g3dState.cam.targetDist * factor));
  }, { passive: false });

  // Search box
  const searchInput = document.getElementById("g3dSearch");
  const clearBtn = document.getElementById("g3dSearchClear");
  searchInput.addEventListener("input", () => {
    g3dState.searchQuery = searchInput.value;
    clearBtn.classList.toggle("show", g3dState.searchQuery.length > 0);
    g3dApplySearchFilter(false);
  });
  searchInput.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") g3dApplySearchFilter(true);
  });
  clearBtn.addEventListener("click", () => {
    searchInput.value = "";
    g3dState.searchQuery = "";
    clearBtn.classList.remove("show");
    g3dApplySearchFilter(false);
  });

  // Scope switcher
  document.querySelectorAll("#g3dScopeGroup .g3d-scope-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      g3dState.scope = btn.dataset.scope || "";
      document.querySelectorAll("#g3dScopeGroup .g3d-scope-btn").forEach(b => b.classList.toggle("active", b === btn));
      loadGraph3dData(true);
    });
  });

  // Toolbar toggles & actions
  const rotBtn = document.getElementById("g3dRotateBtn");
  rotBtn.addEventListener("click", () => {
    g3dState.autoRotate = !g3dState.autoRotate;
    rotBtn.classList.toggle("active", g3dState.autoRotate);
  });

  const lblBtn = document.getElementById("g3dLabelBtn");
  lblBtn.addEventListener("click", () => {
    g3dState.showLabels = !g3dState.showLabels;
    lblBtn.classList.toggle("active", g3dState.showLabels);
  });

  const pilBtn = document.getElementById("g3dPillarBtn");
  pilBtn.addEventListener("click", () => {
    g3dState.showPillars = !g3dState.showPillars;
    pilBtn.classList.toggle("active", g3dState.showPillars);
  });

  const invBtn = document.getElementById("g3dInvalidBtn");
  invBtn.addEventListener("click", () => {
    g3dState.includeInvalidated = !g3dState.includeInvalidated;
    invBtn.classList.toggle("active", g3dState.includeInvalidated);
    loadGraph3dData(false);
  });

  document.getElementById("g3dResetCamBtn").addEventListener("click", g3dResetCamera);
  document.getElementById("g3dRelayoutBtn").addEventListener("click", () => g3dRebuildVisibleGraph(true));
  document.getElementById("g3dRefreshBtn").addEventListener("click", () => loadGraph3dData(false));
  document.getElementById("g3dClearSelBtn").addEventListener("click", () => {
    g3dState.selectedId = null;
    g3dRenderInspector();
  });
  document.getElementById("g3dEmptySyncBtn").addEventListener("click", async () => {
    await triggerPost("/sync", { force: false, step_delay_ms: 0 });
    loadGraph3dData(true);
  });
}

function setActiveView(viewName) {
  const target = viewName === "graph3d" ? "graph3d" : "flow";
  const flowPane = document.getElementById("flowMainPane");
  const g3dPane = document.getElementById("graph3dPane");
  const tabFlow = document.getElementById("tabFlow");
  const tabGraph3d = document.getElementById("tabGraph3d");

  const is3d = target === "graph3d";
  flowPane.classList.toggle("view-hidden", is3d);
  g3dPane.classList.toggle("view-hidden", !is3d);
  tabFlow.classList.toggle("active", !is3d);
  tabGraph3d.classList.toggle("active", is3d);

  g3dState.active = is3d;
  if (is3d) {
    requestAnimationFrame(() => {
      g3dResizeCanvas();
      if (!g3dState.loadedOnce) {
        loadGraph3dData(true);
      }
      g3dStartLoop();
    });
  } else {
    g3dStopLoop();
  }
}

initGraph3dBindings();
document.getElementById("tabFlow").addEventListener("click", () => setActiveView("flow"));
document.getElementById("tabGraph3d").addEventListener("click", () => setActiveView("graph3d"));
"""
