import { useEffect, useRef, useState } from 'react';
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import { getBuildTerminalWsUrl } from '../services/api';

export default function BuildTerminal({ buildId, fullHeight = false }) {
  const containerRef = useRef(null);
  const termRef = useRef(null);
  const [status, setStatus] = useState('connecting');
  const [sessionKey, setSessionKey] = useState(0);

  useEffect(() => {
    if (!buildId || !containerRef.current) return undefined;

    setStatus('connecting');
    const term = new Terminal({
      cursorBlink: true,
      convertEol: true,
      fontSize: 13,
      fontFamily: 'Consolas, "Cascadia Code", ui-monospace, SFMono-Regular, Menlo, monospace',
      theme: {
        background: '#0B1120',
        foreground: '#E2E8F0',
        cursor: '#38BDF8',
        green: '#4ADE80',
        cyan: '#38BDF8',
        red: '#F87171',
      },
    });
    termRef.current = term;
    const fitAddon = new FitAddon();
    term.loadAddon(fitAddon);
    term.open(containerRef.current);

    const safeFit = () => {
      try {
        fitAddon.fit();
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

    const ws = new WebSocket(getBuildTerminalWsUrl(buildId));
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
      term.writeln('\r\n\x1b[31m[WebSocket error — verify backend is running on port 8000]\x1b[0m');
    };
    ws.onclose = () => {
      setStatus('closed');
    };

    const dataDisposable = term.onData((data) => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(data);
      }
    });

    window.addEventListener('resize', safeFit);

    return () => {
      window.removeEventListener('resize', safeFit);
      resizeObserver.disconnect();
      dataDisposable.dispose();
      ws.close();
      term.dispose();
      termRef.current = null;
    };
  }, [buildId, sessionKey]);

  return (
    <div
      onClick={() => termRef.current?.focus()}
      className={`flex flex-col bg-[#0B1120] ${
        fullHeight ? 'min-h-0 flex-1' : 'h-60 border-t border-[#1E293B]'
      }`}
    >
      <div className="flex items-center justify-between border-b border-[#1E293B] px-3 py-1.5 text-[11px] text-slate-300">
        <span className="truncate font-mono font-semibold">
          Terminal · {buildId}
        </span>
        <div className="flex items-center gap-2">
          {status !== 'connected' && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setSessionKey((k) => k + 1);
              }}
              className="rounded bg-slate-700 px-2 py-0.5 text-[10px] font-medium text-white hover:bg-slate-600"
            >
              Reconnect
            </button>
          )}
          <span
            className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
              status === 'connected'
                ? 'bg-emerald-500/20 text-emerald-300'
                : status === 'error'
                  ? 'bg-rose-500/20 text-rose-300'
                  : 'bg-slate-700 text-slate-300'
            }`}
          >
            {status}
          </span>
        </div>
      </div>
      <div ref={containerRef} className="min-h-0 flex-1 overflow-hidden p-2" />
    </div>
  );
}
