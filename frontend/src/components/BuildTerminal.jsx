import { useEffect, useRef, useState } from 'react';
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import {
  createBuildTerminalAccessRemote,
  getBuildTerminalWsUrl,
} from '../services/api';
import { useWorkbenchStore } from '../store/useWorkbenchStore';

export default function BuildTerminal({ buildId, fullHeight = false, isActive = true }) {
  const containerRef = useRef(null);
  const termRef = useRef(null);
  const wsRef = useRef(null);
  const [status, setStatus] = useState('connecting');
  const [sessionKey, setSessionKey] = useState(0);
  const pendingTerminalCommand = useWorkbenchStore((s) => s.pendingTerminalCommand);
  const clearPendingTerminalCommand = useWorkbenchStore(
    (s) => s.clearPendingTerminalCommand
  );
  const editorFontSize = useWorkbenchStore((s) => s.editorFontSize || 14);
  const theme = useWorkbenchStore((s) => s.theme);

  useEffect(() => {
    if (termRef.current) {
      termRef.current.options.fontSize = editorFontSize;
      termRef.current.options.theme =
        theme === 'light'
          ? {
              background: '#FFFFFF',
              foreground: '#1F2430',
              cursor: '#2563EB',
              green: '#15803D',
              cyan: '#2563EB',
              red: '#DC2626',
            }
          : {
              background: '#141519',
              foreground: '#D6DAE4',
              cursor: '#6B9BFF',
              green: '#4ADE80',
              cyan: '#5B93FF',
              red: '#F87171',
            };
    }
  }, [editorFontSize, theme]);

  useEffect(() => {
    if (!buildId || !containerRef.current) return undefined;

    setStatus('connecting');
    const isLight = useWorkbenchStore.getState().theme === 'light';
    const term = new Terminal({
      cursorBlink: true,
      convertEol: true,
      fontSize: useWorkbenchStore.getState().editorFontSize || 14,
      lineHeight: 1.35,
      fontFamily: "'JetBrains Mono', 'Cascadia Code', Consolas, ui-monospace, monospace",
      theme: isLight
        ? {
            background: '#FFFFFF',
            foreground: '#1F2430',
            cursor: '#2563EB',
            green: '#15803D',
            cyan: '#2563EB',
            red: '#DC2626',
          }
        : {
            background: '#141519',
            foreground: '#D6DAE4',
            cursor: '#6B9BFF',
            green: '#4ADE80',
            cyan: '#5B93FF',
            red: '#F87171',
          },
    });
    termRef.current = term;
    const fitAddon = new FitAddon();
    term.loadAddon(fitAddon);
    term.open(containerRef.current);

    const sendResize = () => {
      if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN && term.cols && term.rows) {
        wsRef.current.send(
          JSON.stringify({ __briefmind_resize__: true, cols: term.cols, rows: term.rows })
        );
      }
    };

    const safeFit = () => {
      try {
        fitAddon.fit();
        sendResize();
      } catch {
        // Ignore fit during hidden/unmount transitions
      }
    };
    requestAnimationFrame(() => {
      safeFit();
      term.focus();
    });

    const resizeObserver = new ResizeObserver(safeFit);
    resizeObserver.observe(containerRef.current);

    let ws = null;
    let cancelled = false;
    const connect = async () => {
      try {
        const { ticket } = await createBuildTerminalAccessRemote(buildId);
        if (cancelled) return;
        ws = new WebSocket(getBuildTerminalWsUrl(buildId, ticket));
        wsRef.current = ws;
        ws.onopen = () => {
          setStatus('connected');
          safeFit();
          term.focus();
        };
        ws.onmessage = (event) => {
          if (typeof event.data === 'string') {
            term.write(event.data);
          }
        };
        ws.onerror = () => {
          setStatus('error');
          term.writeln('\r\n\x1b[31m[WebSocket error — verify backend connectivity]\x1b[0m');
        };
        ws.onclose = () => {
          setStatus('closed');
        };
      } catch (error) {
        setStatus('error');
        term.writeln(
          `\r\n\x1b[31m[Terminal access failed: ${error?.response?.data?.detail || error.message}]\x1b[0m`
        );
      }
    };
    void connect();

    const dataDisposable = term.onData((data) => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(data);
      }
    });

    window.addEventListener('resize', safeFit);

    return () => {
      window.removeEventListener('resize', safeFit);
      resizeObserver.disconnect();
      dataDisposable.dispose();
      cancelled = true;
      ws?.close();
      wsRef.current = null;
      term.dispose();
      termRef.current = null;
    };
  }, [buildId, sessionKey]);

  useEffect(() => {
    if (!isActive || !pendingTerminalCommand?.command) return;
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(`${pendingTerminalCommand.command}\r`);
      clearPendingTerminalCommand();
      termRef.current?.focus();
    }
  }, [isActive, pendingTerminalCommand, status, clearPendingTerminalCommand]);

  return (
    <div
      onClick={() => termRef.current?.focus()}
      className={`flex flex-col bg-[var(--bm-terminal)] ${
        fullHeight ? 'min-h-0 flex-1' : 'h-60 border-t border-[var(--bm-border)]'
      }`}
    >
      <div className="flex h-[30px] shrink-0 items-center justify-between border-b border-[var(--bm-border)] px-3.5 text-[12px] text-[var(--bm-text-muted)]">
        <span className="truncate font-mono">shell · {buildId}</span>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              setSessionKey((k) => k + 1);
            }}
            className="rounded-md bg-[var(--bm-hover)] px-2.5 py-0.5 text-[11.5px] font-medium text-[var(--bm-text-bright)] hover:bg-[var(--bm-border-strong)]"
            title="Restart terminal session and re-sync workspace files"
          >
            {status === 'connected' ? 'Restart' : 'Reconnect'}
          </button>
          <span
            className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
              status === 'connected'
                ? 'bg-emerald-500/20 text-emerald-400'
                : status === 'error'
                  ? 'bg-rose-500/20 text-rose-400'
                  : 'bg-[var(--bm-hover)] text-[var(--bm-text-secondary)]'
            }`}
          >
            {status}
          </span>
        </div>
      </div>
      <div ref={containerRef} className="min-h-0 flex-1 overflow-hidden p-2.5" />
    </div>
  );
}
