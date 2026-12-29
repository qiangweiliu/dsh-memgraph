/**
 * DeepSeek Harness (dsh) Client Bundle for @dsh-memgraph/dsh-sidebar-ui:
 * Mounts a left-sidebar action button (`sidebar.footer.action`) with a live pulsing
 * execution-state badge and opens the real-time Top-to-Bottom Flow UI in a floating modal.
 */
window.__ModuleLoader__.load({
  id: '@dsh-memgraph/dsh-sidebar-ui',
  factory: (require) => {
    var module = { exports: {} };
    var exports = module.exports;
    Object.defineProperty(exports, Symbol.toStringTag, { value: 'Module' });

    const React = require('react');
    const h = React.createElement;
    let createPortal = null;
    try {
      createPortal = require('react-dom')?.createPortal || null;
    } catch {
      createPortal = null;
    }

    const NS = 'dsh-memgraph-sidebar-ui';
    const STYLE_ID = 'dsh-memgraph-client-styles';
    const DAEMON_FALLBACK = 'http://127.0.0.1:18765';

    function ensureStyles() {
      if (typeof document === 'undefined' || document.getElementById(STYLE_ID)) return;
      const style = document.createElement('style');
      style.id = STYLE_ID;
      style.textContent = `
        .dsh-mg-btn {
          display: inline-flex; align-items: center; gap: 8px;
          width: 100%; min-height: 32px; padding: 6px 10px;
          border-radius: 8px; border: 1px solid transparent;
          background: transparent; color: inherit; cursor: pointer;
          font-size: 13px; font-weight: 500; text-align: left;
          transition: background 0.18s ease, border-color 0.18s ease;
        }
        .dsh-mg-btn.compact {
          width: 34px; height: 34px; padding: 0; justify-content: center;
          position: relative;
        }
        .dsh-mg-btn:hover {
          background: rgba(91, 155, 255, 0.12);
          border-color: rgba(91, 155, 255, 0.35);
        }
        .dsh-mg-label {
          flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
        }
        .dsh-mg-dot {
          width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0;
          background: #71717a; transition: background 0.2s, box-shadow 0.2s;
        }
        .dsh-mg-btn.compact .dsh-mg-dot {
          position: absolute; top: 5px; right: 5px; width: 7px; height: 7px;
        }
        .dsh-mg-dot.running {
          background: #5b9bff; box-shadow: 0 0 10px rgba(91, 155, 255, 0.85);
          animation: dshMgPulse 1.1s infinite;
        }
        .dsh-mg-dot.done { background: #42d9a8; box-shadow: 0 0 8px rgba(66, 217, 168, 0.65); }
        .dsh-mg-dot.cancelled { background: #f59e0b; box-shadow: 0 0 8px rgba(245, 158, 11, 0.65); }
        .dsh-mg-dot.error { background: #f45b69; box-shadow: 0 0 8px rgba(244, 91, 105, 0.75); }
        .dsh-mg-backdrop {
          position: fixed; inset: 0; z-index: 2147483000;
          background: rgba(8, 8, 10, 0.76); backdrop-filter: blur(6px);
          display: flex; align-items: center; justify-content: center;
          padding: 20px; box-sizing: border-box;
        }
        .dsh-mg-backdrop.docked {
          background: transparent; backdrop-filter: none;
          justify-content: flex-end; align-items: stretch;
          padding: 0; pointer-events: none;
        }
        .dsh-mg-modal {
          width: min(1280px, 94vw); height: min(840px, 90vh);
          background: #131316; border: 1px solid rgba(255, 255, 255, 0.14);
          border-radius: 14px; box-shadow: 0 28px 80px rgba(0, 0, 0, 0.72);
          display: flex; flex-direction: column; overflow: hidden;
          box-sizing: border-box; pointer-events: auto;
        }
        .dsh-mg-modal.docked {
          width: min(680px, 48vw); height: 100vh; max-height: 100vh;
          border-radius: 0; border-right: none; border-top: none; border-bottom: none;
          box-shadow: -16px 0 48px rgba(0, 0, 0, 0.62);
        }
        .dsh-mg-bar {
          flex: 0 0 auto;
          display: flex; align-items: center; justify-content: space-between;
          padding: 10px 16px; background: #18181c;
          border-bottom: 1px solid rgba(255, 255, 255, 0.08);
          color: rgba(255, 255, 255, 0.92); font-size: 13px; font-weight: 600;
        }
        .dsh-mg-bar-actions { display: flex; align-items: center; gap: 8px; }
        .dsh-mg-bar-btn {
          background: #222228; color: rgba(255, 255, 255, 0.86);
          border: 1px solid rgba(255, 255, 255, 0.14);
          border-radius: 8px; padding: 4px 11px; cursor: pointer; font-size: 12px;
        }
        .dsh-mg-bar-btn:hover {
          border-color: rgba(91, 155, 255, 0.55); color: #5b9bff;
          background: rgba(91, 155, 255, 0.14);
        }
        .dsh-mg-iframe-wrap {
          position: relative; flex: 1 1 0%; min-height: 0; width: 100%;
          background: #131316; overflow: hidden;
        }
        .dsh-mg-loading {
          position: absolute; inset: 0; z-index: 2;
          display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px;
          background: #131316; color: rgba(255, 255, 255, 0.72); font-size: 13px;
        }
        .dsh-mg-iframe {
          position: absolute; top: 0; left: 0; right: 0; bottom: 0;
          width: 100% !important; height: 100% !important; min-height: 100%;
          border: 0; display: block; background: #131316;
        }
        @keyframes dshMgPulse { 0%, 100% { opacity: 1; transform: scale(1); } 50% { opacity: 0.45; transform: scale(1.25); } }
      `;
      document.head.appendChild(style);
    }

    function GraphIcon() {
      return h(
        'svg',
        {
          viewBox: '0 0 24 24',
          width: 16,
          height: 16,
          fill: 'none',
          stroke: 'currentColor',
          strokeWidth: 1.9,
          strokeLinecap: 'round',
          strokeLinejoin: 'round',
          'aria-hidden': 'true',
          style: { flexShrink: 0 },
        },
        h('circle', { cx: 5, cy: 12, r: 2.3 }),
        h('circle', { cx: 12, cy: 5, r: 2.3 }),
        h('circle', { cx: 19, cy: 12, r: 2.3 }),
        h('circle', { cx: 12, cy: 19, r: 2.3 }),
        h('line', { x1: 7.1, y1: 10.2, x2: 10.2, y2: 7.1 }),
        h('line', { x1: 13.8, y1: 7.1, x2: 16.9, y2: 10.2 }),
        h('line', { x1: 7.1, y1: 13.8, x2: 10.2, y2: 16.9 }),
        h('line', { x1: 13.8, y1: 16.9, x2: 16.9, y2: 13.8 }),
      );
    }

    function useMemGraphStatus() {
      const [status, setStatus] = React.useState({
        busy: false,
        status: 'idle',
        pipeline: null,
        current_stage_label: null,
      });

      React.useEffect(() => {
        if (typeof EventSource === 'undefined') return undefined;
        let closed = false;
        let es = null;

        const connect = (url, allowFallback) => {
          if (closed) return;
          es = new EventSource(url);
          es.onmessage = (ev) => {
            try {
              const msg = JSON.parse(ev.data);
              if (msg.event === 'snapshot' && msg.status) {
                setStatus(msg.status);
              } else if (msg.event === 'run_started' && msg.run) {
                setStatus({
                  busy: true,
                  status: 'running',
                  pipeline: msg.run.pipeline,
                  current_stage_label: msg.run.title,
                });
              } else if (msg.event === 'stage_updated' && msg.stage) {
                setStatus((prev) => ({
                  busy: msg.stage.state === 'running',
                  status: msg.stage.state === 'error' ? 'error' : 'running',
                  pipeline: msg.pipeline || prev.pipeline,
                  current_stage_label: msg.stage.label,
                }));
              } else if (msg.event === 'run_finished' && msg.run) {
                setStatus({
                  busy: false,
                  status: msg.run.status || 'done',
                  pipeline: msg.run.pipeline,
                  current_stage_label: null,
                });
              }
            } catch {
              // ignore malformed SSE payloads
            }
          };
          es.onerror = () => {
            if (allowFallback && !closed) {
              es.close();
              connect(`${DAEMON_FALLBACK}/events`, false);
            }
          };
        };

        connect('/memgraph/events', true);
        return () => {
          closed = true;
          try { es?.close(); } catch { /* noop */ }
        };
      }, []);

      return status;
    }

    function FlowModal({ open, onClose }) {
      const [reloadSeq, setReloadSeq] = React.useState(0);
      const [loaded, setLoaded] = React.useState(false);
      const [docked, setDocked] = React.useState(false);
      const iframeRef = React.useRef(null);

      React.useEffect(() => {
        if (open) setLoaded(false);
      }, [open, reloadSeq]);

      React.useEffect(() => {
        if (!open || typeof window === 'undefined') return undefined;
        const onKey = (ev) => {
          if (ev.key === 'Escape') onClose();
        };
        const onMsg = (ev) => {
          if (ev?.data?.type === 'dsh-memgraph:toggle-dock') {
            setDocked((prev) => {
              const next = !prev;
              try {
                iframeRef.current?.contentWindow?.postMessage(
                  { type: 'dsh-memgraph:dock-state', docked: next },
                  '*',
                );
              } catch { /* noop */ }
              return next;
            });
          }
        };
        window.addEventListener('keydown', onKey);
        window.addEventListener('message', onMsg);
        return () => {
          window.removeEventListener('keydown', onKey);
          window.removeEventListener('message', onMsg);
        };
      }, [open, onClose]);

      if (!open) return null;

      // Always prefer same-origin `/memgraph/ui` mounted on DSH webServer (triggers ensureDaemon & avoids CSP blank screen)
      const isHttpOrigin = typeof window !== 'undefined' && /^https?:/i.test(window.location?.protocol || '');
      const baseUi = isHttpOrigin ? '/memgraph/ui' : `${DAEMON_FALLBACK}/ui`;
      const uiUrl = `${baseUi}?embedded=modal&_r=${reloadSeq}`;
      const openExternalUrl = isHttpOrigin ? '/memgraph/ui' : `${DAEMON_FALLBACK}/ui`;

      const modalNode = h(
        'div',
        {
          className: docked ? 'dsh-mg-backdrop docked' : 'dsh-mg-backdrop',
          onClick: (ev) => {
            if (!docked && ev.target === ev.currentTarget) onClose();
          },
        },
        h(
          'div',
          {
            className: docked ? 'dsh-mg-modal docked' : 'dsh-mg-modal',
            role: 'dialog',
            'aria-label': 'dsh-memgraph 全局记忆图谱',
          },
          h(
            'div',
            { className: 'dsh-mg-bar' },
            h('span', null, 'dsh-memgraph · 全局记忆图谱'),
            h(
              'div',
              { className: 'dsh-mg-bar-actions' },
              h(
                'button',
                {
                  type: 'button',
                  className: 'dsh-mg-bar-btn',
                  onClick: () => setReloadSeq((n) => n + 1),
                },
                '重新加载',
              ),
              h(
                'button',
                {
                  type: 'button',
                  className: 'dsh-mg-bar-btn',
                  onClick: () => window.open(openExternalUrl, '_blank', 'noopener'),
                },
                '浏览器打开',
              ),
              h(
                'button',
                { type: 'button', className: 'dsh-mg-bar-btn', onClick: onClose },
                '关闭 (ESC)',
              ),
            ),
          ),
          h(
            'div',
            { className: 'dsh-mg-iframe-wrap' },
            !loaded
              ? h('div', { className: 'dsh-mg-loading' }, '正在连接本地记忆图谱引擎…')
              : null,
            h('iframe', {
              ref: iframeRef,
              key: reloadSeq,
              className: 'dsh-mg-iframe',
              src: uiUrl,
              title: 'dsh-memgraph 全局记忆图谱',
              onLoad: () => {
                setLoaded(true);
                try {
                  iframeRef.current?.contentWindow?.postMessage(
                    { type: 'dsh-memgraph:dock-state', docked },
                    '*',
                  );
                } catch { /* noop */ }
              },
            }),
          ),
        ),
      );

      if (createPortal && typeof document !== 'undefined' && document.body) {
        return createPortal(modalNode, document.body);
      }
      return modalNode;
    }

    function MemGraphSidebarButton(props) {
      const wide = props?.wide !== false;
      const [open, setOpen] = React.useState(false);
      const live = useMemGraphStatus();

      React.useEffect(() => {
        ensureStyles();
      }, []);

      const dotCls = live.busy
        ? 'dsh-mg-dot running'
        : live.status === 'error'
          ? 'dsh-mg-dot error'
          : live.status === 'cancelled'
            ? 'dsh-mg-dot cancelled'
            : live.status === 'done'
              ? 'dsh-mg-dot done'
              : 'dsh-mg-dot';

      const tooltip = live.busy
        ? `记忆图谱流程（执行中：${live.current_stage_label || live.pipeline || ''}）`
        : live.status === 'cancelled'
          ? '记忆图谱流程（最近一次已安全中断）'
          : '记忆图谱流程（点击打开实时执行流程图）';

      return h(
        React.Fragment,
        null,
        h(
          'button',
          {
            type: 'button',
            className: wide ? 'dsh-mg-btn' : 'dsh-mg-btn compact',
            title: tooltip,
            onClick: () => setOpen(true),
          },
          h(GraphIcon),
          wide ? h('span', { className: 'dsh-mg-label' }, '记忆图谱') : null,
          h('span', { className: dotCls }),
        ),
        h(FlowModal, { open, onClose: () => setOpen(false) }),
      );
    }

    exports.name = NS;
    exports.inject = ['slots'];
    exports.apply = function apply(ctx) {
      if (!ctx || !ctx.slots || typeof ctx.slots.register !== 'function') return () => {};
      ensureStyles();

      const token = Symbol('dsh-memgraph-client-instance');
      if (typeof window !== 'undefined') {
        if (typeof window.__DSH_MEMGRAPH_DISPOSE__ === 'function') {
          try { window.__DSH_MEMGRAPH_DISPOSE__(); } catch { /* noop */ }
        }
        window.__DSH_MEMGRAPH_TOKEN__ = token;
      }

      const register = () =>
        ctx.slots.register(
          { name: 'sidebar.footer.action', id: 'dsh-memgraph-flow', order: 50 },
          MemGraphSidebarButton,
        );

      const off = typeof ctx.slots.inject === 'function'
        ? ctx.slots.inject('sidebar.footer.action', register)
        : register();

      const dispose = () => {
        try { if (typeof off === 'function') off(); } catch { /* noop */ }
        if (typeof window !== 'undefined' && window.__DSH_MEMGRAPH_TOKEN__ === token) {
          window.__DSH_MEMGRAPH_TOKEN__ = null;
          window.__DSH_MEMGRAPH_DISPOSE__ = null;
        }
      };

      if (typeof window !== 'undefined') {
        window.__DSH_MEMGRAPH_DISPOSE__ = dispose;
      }
      return dispose;
    };

    return module.exports;
  },
});
