import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Loader2,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import {
  createBuildTerminalAccessRemote,
  getLocalClientId,
  getPreviewViewerWsUrl,
} from '../services/api';

const VIEWPORT_DIMS = {
  desktop: { width: 1280, height: 800 },
  tablet: { width: 768, height: 960 },
  mobile: { width: 390, height: 780 },
};

export default function PrivateBrowser({ buildId, viewport = 'desktop', reloadNonce = 0, navigateCommand = null }) {
  const wsRef = useRef(null);
  const imgRef = useRef(null);
  const [viewerStatus, setViewerStatus] = useState('connecting');
  const [stage, setStage] = useState('viewer_connecting');
  const [verified, setVerified] = useState(false);
  const [verification, setVerification] = useState(null);
  const [frameSrc, setFrameSrc] = useState('');
  const [frameDims, setFrameDims] = useState(VIEWPORT_DIMS.desktop);
  const [currentUrl, setCurrentUrl] = useState('http://127.0.0.1/');
  const [error, setError] = useState('');
  const retries = useRef(0);
  const [firstFrameMs, setFirstFrameMs] = useState(null);
  const [connectNonce, setConnectNonce] = useState(0);

  const sendMsg = (payload) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
    }
  };

  useEffect(() => {
    if (!buildId) return undefined;
    let disposed = false;
    const connectionStart = performance.now();
    let receivedFrame = false;
    setFirstFrameMs(null);
    setFrameSrc('');
    setVerified(false);
    setVerification(null);
    let reconnectTimer;
    const retry = () => {
      if (disposed || retries.current >= 4) return;
      reconnectTimer = window.setTimeout(() => setConnectNonce(n => n + 1), 1000 * 2 ** retries.current++);
    };
    setViewerStatus('connecting');
    setStage('viewer_connecting');
    setError('');

    const connect = async () => {
      let ticket = '';
      try {
        const res = await createBuildTerminalAccessRemote(buildId);
        ticket = res?.ticket || '';
      } catch (err) {
        if (!disposed) {
          setViewerStatus('error');
          if (!err.response || err.response.status >= 500) retry();
          setError(err?.response?.data?.detail || err.message);
        }
        return;
      }
      if (disposed) return;

      const ws = new WebSocket(getPreviewViewerWsUrl(buildId));
      wsRef.current = ws;

      ws.onopen = () => {
        if (disposed) return ws.close();
        ws.send(JSON.stringify({ type: 'auth', ticket, client_id: getLocalClientId() || undefined }));
        const dims = VIEWPORT_DIMS[viewport] || VIEWPORT_DIMS.desktop;
        ws.send(JSON.stringify({ type: 'resize', width: dims.width, height: dims.height }));
      };

      ws.onmessage = (event) => {
        if (disposed || typeof event.data !== 'string') return;
        let msg;
        try {
          msg = JSON.parse(event.data);
        } catch {
          return;
        }
        if (msg.type === 'frame' && msg.data) {
          if (!receivedFrame) {
            setFirstFrameMs(Math.round(performance.now() - connectionStart));
            receivedFrame = true;
          }
          retries.current = 0;
          setViewerStatus('connected');
          setFrameSrc(`data:${msg.mime || 'image/jpeg'};base64,${msg.data}`);
          setFrameDims({ width: msg.width || 1280, height: msg.height || 800 });
          if (msg.url) setCurrentUrl(msg.url);
          setStage((prev) => (prev === 'app_verified' ? 'app_verified' : 'first_frame'));
          sendMsg({ type: 'ack', seq: msg.seq });
        } else if (msg.type === 'status') {
          if (msg.stage) setStage(msg.stage);
          if (typeof msg.verified === 'boolean') setVerified(msg.verified);
          if (msg.verification) setVerification(msg.verification);
        } else if (msg.type === 'error') {
          setError(msg.message || 'Private browser error');
        }
      };

      ws.onclose = (ev) => {
        if (wsRef.current === ws) wsRef.current = null;
        if (!disposed) {
          setViewerStatus('closed');
          setVerified(false);
          setStage('disconnected');
          setFrameSrc('');
          if ([1001, 1006, 1011, 1012, 1013].includes(ev.code)) retry();
          if (ev.reason) setError(`${ev.reason} (code ${ev.code})`);
        }
      };
    };

    void connect();
    return () => {
      disposed = true;
      window.clearTimeout(reconnectTimer);
      try {
        wsRef.current?.close(1000, 'PrivateBrowser unmounted');
      } catch {
        // Ignore
      }
      wsRef.current = null;
    };
  }, [buildId, connectNonce]);

  useEffect(() => {
    const dims = VIEWPORT_DIMS[viewport] || VIEWPORT_DIMS.desktop;
    sendMsg({ type: 'resize', width: dims.width, height: dims.height });
  }, [viewport]);

  useEffect(() => {
    if (reloadNonce > 0) sendMsg({ type: 'reload' });
  }, [reloadNonce]);

  useEffect(() => {
    if (navigateCommand?.path) {
      sendMsg({ type: 'navigate', path: navigateCommand.path });
    }
  }, [navigateCommand?.nonce]);

  const toCanvasCoords = (e) => {
    const img = imgRef.current;
    if (!img) return { x: 0, y: 0 };
    const rect = img.getBoundingClientRect();
    const scaleX = frameDims.width / Math.max(1, rect.width);
    const scaleY = frameDims.height / Math.max(1, rect.height);
    return {
      x: Math.round((e.clientX - rect.left) * scaleX),
      y: Math.round((e.clientY - rect.top) * scaleY),
    };
  };

  const handleClick = (e) => {
    e.currentTarget.parentElement?.focus({ preventScroll: true });
    const { x, y } = toCanvasCoords(e);
    sendMsg({ type: 'click', x, y, button: 'left', clickCount: e.detail === 2 ? 2 : 1 });
  };

  const handleWheel = (e) => {
    sendMsg({ type: 'wheel', deltaX: e.deltaX, deltaY: e.deltaY });
  };

  const handleKeyDown = (e) => {
    if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Backspace', 'Tab', 'Enter', 'Escape', ' '].includes(e.key)) {
      e.preventDefault();
    }
    if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      sendMsg({ type: 'type', text: e.key });
    } else {
      sendMsg({ type: 'keydown', key: e.key });
    }
  };

  const handleKeyUp = (e) => {
    if (e.key.length > 1) {
      sendMsg({ type: 'keyup', key: e.key });
    }
  };

  return (
    <div className="flex h-full w-full flex-col overflow-hidden rounded-lg border border-[var(--bm-border)] bg-[#0f1117]">
      {/* Private Browser Controls + Security Notice */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--bm-border)] bg-[var(--bm-panel)] px-3 py-1.5 text-[12px]">
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => sendMsg({ type: 'back' })}
            className="rounded p-1 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)]"
            title="Back"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => sendMsg({ type: 'forward' })}
            className="rounded p-1 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)]"
            title="Forward"
          >
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => sendMsg({ type: 'reload' })}
            className="rounded p-1 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)]"
            title="Reload inside private VM"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
          <span className="ml-1 font-mono text-[11.5px] text-[var(--bm-text-muted)]">
            {currentUrl}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-300">
            <AlertTriangle className="h-3 w-3" />
            Isolated sandbox · test data only
          </span>
          <span
            className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${
              verified
                ? 'bg-emerald-500/15 text-emerald-400'
                : 'bg-sky-500/15 text-sky-300'
            }`}
          >
            {verified ? (
              <CheckCircle2 className="h-3 w-3" />
            ) : (
              <ShieldCheck className="h-3 w-3" />
            )}
            {stage.replaceAll('_', ' ')}
            {viewerStatus === 'connected' && firstFrameMs !== null && (
              <span title="Time from viewer connection attempt to first received frame, including ticket request">
                · First frame {firstFrameMs} ms
              </span>
            )}
          </span>
          {['closed', 'error'].includes(viewerStatus) && (
            <button
              type="button"
              onClick={() => { retries.current = 0; setConnectNonce((n) => n + 1); }}
              className="rounded bg-[var(--bm-accent)] px-2 py-0.5 text-[11px] font-medium text-white"
            >
              Reconnect
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="border-b border-rose-500/30 bg-rose-500/10 px-3 py-1.5 text-[12px] text-rose-300">
          {error}
        </div>
      )}

      {verification?.viteOverlay && (
        <div className="border-b border-amber-500/30 bg-amber-500/10 px-3 py-1.5 text-[12px] text-amber-300">
          Vite error overlay detected inside the preview sandbox. Inspect your files or terminal logs.
        </div>
      )}

      {/* Interactive Stream Surface */}
      <div
        tabIndex={0}
        onKeyDown={handleKeyDown}
        onKeyUp={handleKeyUp}
        onWheel={handleWheel}
        className="flex min-h-0 flex-1 items-center justify-center overflow-auto p-2 outline-none focus:ring-1 focus:ring-[var(--bm-accent)]/50"
      >
        {frameSrc ? (
          <img
            ref={imgRef}
            src={frameSrc}
            alt="Isolated Private Browser Preview"
            draggable={false}
            onClick={handleClick}
            className="max-h-full max-w-full cursor-pointer rounded border border-[var(--bm-border)] bg-white shadow-lg select-none"
          />
        ) : (
          <div className="flex flex-col items-center gap-2 text-[13px] text-[var(--bm-text-muted)]">
            <Loader2 className="h-6 w-6 animate-spin text-[var(--bm-accent)]" />
            <span>Connecting isolated Chromium viewer ({stage})…</span>
          </div>
        )}
      </div>
    </div>
  );
}
