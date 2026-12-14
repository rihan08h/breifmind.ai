#!/usr/bin/env node
/**
 * BriefMind Private Browser Controller (runs inside an isolated E2B sandbox).
 *
 * Loads ONLY the sandbox loopback app URL (http://127.0.0.1:<APP_PORT>) in
 * headless Chromium, verifies real rendering/assets/API health, and streams
 * bounded JPEG frames + validated user input over an authenticated WebSocket
 * consumed exclusively by BriefMind's FastAPI relay.
 */
import http from 'node:http';
import crypto from 'node:crypto';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { URL } from 'node:url';

const require = createRequire(import.meta.url);

const VIEWER_PORT = Number(process.env.BRIEFMIND_VIEWER_PORT || 9223);
const TARGET_URL = process.env.BRIEFMIND_PREVIEW_TARGET_URL || 'http://127.0.0.1:5173/';
const VIEWER_SECRET = process.env.BRIEFMIND_VIEWER_SECRET || '';
const API_CHECK_PATH = process.env.BRIEFMIND_API_CHECK_PATH || '';
const MAX_FRAME_BYTES = 450 * 1024;
const MAX_CLIENT_MSG_BYTES = 16 * 1024;
const ALLOWED_ORIGIN = new URL(TARGET_URL).origin;

let browser = null;
let context = null;
let page = null;
let viewport = { width: 1280, height: 800 };
let stage = 'viewer_starting';
let initStartedAt = Date.now();
let lastError = null;
let frameSeq = 0;
let lastVerification = {
  verified: false,
  nonBlank: false,
  viteOverlay: false,
  pageErrors: [],
  failedAssets: [],
  apiCheck: null,
};

const pageErrors = [];
const failedAssets = [];

function ensureBrowsersPath() {
  if (process.env.PLAYWRIGHT_BROWSERS_PATH && fs.existsSync(process.env.PLAYWRIGHT_BROWSERS_PATH)) {
    return;
  }
  for (const candidate of ['/opt/ms-playwright', '/tmp/bm-pw/browsers', '/home/user/.cache/ms-playwright', '/root/.cache/ms-playwright']) {
    if (fs.existsSync(candidate)) {
      process.env.PLAYWRIGHT_BROWSERS_PATH = candidate;
      return;
    }
  }
}

async function loadPlaywright() {
  ensureBrowsersPath();
  const searchDirs = [
    '/opt/briefmind-browser/node_modules',
    '/tmp/bm-pw/node_modules',
    ...(process.env.NODE_PATH ? process.env.NODE_PATH.split(':').filter(Boolean) : []),
    '/usr/local/lib/node_modules',
    '/usr/lib/node_modules',
  ];

  // Note: Node ESM `import()` ignores NODE_PATH, so resolve via createRequire across known template/install dirs first.
  for (const dir of searchDirs) {
    for (const modName of ['playwright', 'playwright-core']) {
      const target = path.join(dir, modName);
      if (!fs.existsSync(target)) continue;
      try {
        const mod = require(target);
        if (mod?.chromium) return mod.chromium;
      } catch {
        // Try next candidate
      }
    }
  }

  for (const modName of ['playwright', 'playwright-core']) {
    try {
      const mod = require(modName);
      if (mod?.chromium) return mod.chromium;
    } catch {
      // Try ESM fallback
    }
    try {
      const mod = await import(modName);
      if (mod?.chromium) return mod.chromium;
    } catch {
      // Try next candidate
    }
  }
  throw new Error('Playwright/Chromium runtime is not installed in the sandbox.');
}

async function initBrowser() {
  initStartedAt = Date.now();
  stage = 'loading_playwright';
  const chromium = await loadPlaywright();
  stage = 'launching_chromium';
  browser = await chromium.launch({
    headless: true,
    args: [
      '--no-sandbox',
      '--disable-setuid-sandbox',
      '--disable-dev-shm-usage',
      '--disable-gpu',
      '--disable-background-networking',
    ],
  });
  console.log(`[briefmind-viewer] Chromium launched in ${Date.now() - initStartedAt}ms`);
  stage = 'creating_page';
  context = await browser.newContext({
    viewport,
    deviceScaleFactor: 1,
  });
  page = await context.newPage();

  // Restrict outbound page requests strictly to loopback app & safe data/blob URLs.
  await page.route('**/*', (route) => {
    try {
      const reqUrl = route.request().url();
      if (
        reqUrl.startsWith('data:') ||
        reqUrl.startsWith('blob:') ||
        reqUrl.startsWith('about:') ||
        new URL(reqUrl).origin === ALLOWED_ORIGIN
      ) {
        return route.continue();
      }
      return route.abort('blockedbyclient');
    } catch {
      return route.abort('blockedbyclient');
    }
  });

  page.on('pageerror', (err) => {
    pageErrors.push(String(err?.message || err).slice(0, 240));
    if (pageErrors.length > 20) pageErrors.shift();
  });
  page.on('response', async (res) => {
    const reqType = res.request().resourceType();
    if (res.status() >= 400 && ['script', 'stylesheet', 'document'].includes(reqType)) {
      let detail = '';
      if (res.status() >= 500) {
        try {
          const txt = await res.text();
          detail = txt.replace(/\s+/g, ' ').trim().slice(0, 320);
        } catch {}
      }
      failedAssets.push({
        url: res.url().slice(0, 200),
        status: res.status(),
        type: reqType,
        ...(detail ? { detail } : {}),
      });
      if (failedAssets.length > 20) failedAssets.shift();
    }
  });

  stage = 'loading_app';
  await page.goto(TARGET_URL, { waitUntil: 'domcontentloaded', timeout: 30000 });
  console.log(`[briefmind-viewer] DOM loaded in ${Date.now() - initStartedAt}ms`);
  stage = 'hydrating_app';
  // Wait briefly for SPA hydration only until DOM content or Vite error overlay appears.
  await page
    .waitForFunction(
      () => {
        if (document.querySelector('vite-error-overlay')) return true;
        const textLen = (document.body?.innerText || '').trim().length;
        const root = document.querySelector('#root, #app, main, [data-reactroot]');
        return textLen > 0 || (root ? root.children.length > 0 : false);
      },
      { timeout: 1800 }
    )
    .catch(() => null);
  stage = 'verifying_page';
  await runVerification();
  stage = lastVerification.verified ? 'app_verified' : 'viewer_ready';
}

async function runVerification() {
  if (!page) return lastVerification;
  try {
    const domCheck = await page.evaluate(() => {
      const overlayEl = document.querySelector('vite-error-overlay');
      const overlay = Boolean(overlayEl);
      let overlayMessage = '';
      if (overlayEl && overlayEl.shadowRoot) {
        const msg = overlayEl.shadowRoot.querySelector('.message-body, .message')?.textContent || '';
        const file = overlayEl.shadowRoot.querySelector('.file')?.textContent || '';
        const frame = overlayEl.shadowRoot.querySelector('.frame')?.textContent || '';
        overlayMessage = [msg, file, frame]
          .map((s) => s.replace(/\s+/g, ' ').trim())
          .filter(Boolean)
          .join(' | ')
          .slice(0, 500);
      }
      const textLen = (document.body?.innerText || '').trim().length;
      const rootEl = document.querySelector('#root, #app, main, [data-reactroot]');
      const rootKids = (rootEl || document.body)?.querySelectorAll(':scope > :not(script,style,link,template,noscript,vite-error-overlay)').length || 0;
      return {
        overlay,
        overlayMessage,
        nonBlank: textLen > 0 || rootKids > 0,
        title: document.title || '',
        url: window.location.href,
      };
    });

    let apiCheck = null;
    if (API_CHECK_PATH) {
      apiCheck = await page.evaluate(async (apiPath) => {
        try {
          const r = await fetch(apiPath, { method: 'GET' });
          const ct = r.headers.get('content-type') || '';
          const txt = await r.text();
          let isJson = false;
          try {
            JSON.parse(txt);
            isJson = true;
          } catch {}
          return { ok: r.ok && isJson, status: r.status, contentType: ct };
        } catch (err) {
          return { ok: false, error: String(err?.message || err).slice(0, 140) };
        }
      }, API_CHECK_PATH);
    }

    const verified =
      domCheck.nonBlank &&
      !domCheck.overlay &&
      pageErrors.length === 0 &&
      failedAssets.length === 0 &&
      (!apiCheck || apiCheck.ok);

    lastVerification = {
      verified,
      nonBlank: domCheck.nonBlank,
      viteOverlay: domCheck.overlay,
      viteOverlayMessage: domCheck.overlayMessage || '',
      overlayError: domCheck.overlayMessage || '',
      title: domCheck.title,
      url: domCheck.url,
      pageErrors: [...pageErrors],
      failedAssets: [...failedAssets],
      apiCheck,
    };
  } catch (err) {
    lastVerification = {
      ...lastVerification,
      verified: false,
      error: String(err?.message || err).slice(0, 200),
    };
  }
  return lastVerification;
}

async function captureFrame() {
  if (!page) return null;
  let buf = await page.screenshot({ type: 'jpeg', quality: 72 });
  if (buf.length > MAX_FRAME_BYTES) {
    buf = await page.screenshot({ type: 'jpeg', quality: 45 });
  }
  if (buf.length > MAX_FRAME_BYTES) {
    return null;
  }
  frameSeq += 1;
  return {
    type: 'frame',
    seq: frameSeq,
    mime: 'image/jpeg',
    width: viewport.width,
    height: viewport.height,
    url: page.url(),
    title: await page.title().catch(() => ''),
    data: buf.toString('base64'),
  };
}

async function handleInputMessage(msg) {
  if (!page || !msg || typeof msg !== 'object') return false;
  const clamp = (val, max) => Math.max(0, Math.min(max, Number(val) || 0));
  switch (msg.type) {
    case 'click':
      await page.mouse.click(clamp(msg.x, viewport.width), clamp(msg.y, viewport.height), {
        button: ['left', 'right', 'middle'].includes(msg.button) ? msg.button : 'left',
        clickCount: msg.clickCount === 2 ? 2 : 1,
      });
      return true;
    case 'mousedown':
      await page.mouse.move(clamp(msg.x, viewport.width), clamp(msg.y, viewport.height));
      await page.mouse.down();
      return true;
    case 'mouseup':
      await page.mouse.move(clamp(msg.x, viewport.width), clamp(msg.y, viewport.height));
      await page.mouse.up();
      return true;
    case 'mousemove':
      await page.mouse.move(clamp(msg.x, viewport.width), clamp(msg.y, viewport.height));
      return false;
    case 'wheel':
      await page.mouse.wheel(
        Math.max(-1200, Math.min(1200, Number(msg.deltaX) || 0)),
        Math.max(-1200, Math.min(1200, Number(msg.deltaY) || 0))
      );
      return true;
    case 'keydown':
      if (typeof msg.key === 'string' && msg.key.length <= 32) {
        await page.keyboard.down(msg.key);
      }
      return true;
    case 'keyup':
      if (typeof msg.key === 'string' && msg.key.length <= 32) {
        await page.keyboard.up(msg.key);
      }
      return false;
    case 'type':
      if (typeof msg.text === 'string' && msg.text.length <= 512) {
        await page.keyboard.insertText(msg.text);
      }
      return true;
    case 'resize': {
      const w = Math.max(320, Math.min(1920, Number(msg.width) || 1280));
      const h = Math.max(320, Math.min(1200, Number(msg.height) || 800));
      viewport = { width: w, height: h };
      await page.setViewportSize(viewport);
      return true;
    }
    case 'reload':
      pageErrors.length = 0;
      failedAssets.length = 0;
      await page.reload({ waitUntil: 'domcontentloaded', timeout: 20000 });
      await runVerification();
      return true;
    case 'back':
      await page.goBack({ timeout: 10000 }).catch(() => null);
      return true;
    case 'forward':
      await page.goForward({ timeout: 10000 }).catch(() => null);
      return true;
    case 'navigate': {
      const rawPath = typeof msg.path === 'string' ? msg.path : '/';
      const resolved = new URL(rawPath, ALLOWED_ORIGIN);
      if (resolved.origin !== ALLOWED_ORIGIN) {
        throw new Error('Navigation outside sandbox loopback origin is forbidden.');
      }
      pageErrors.length = 0;
      failedAssets.length = 0;
      await page.goto(resolved.href, { waitUntil: 'domcontentloaded', timeout: 20000 });
      await runVerification();
      return true;
    }
    case 'verify':
      await runVerification();
      return true;
    default:
      return false;
  }
}

// Minimal RFC 6455 WebSocket frame encoder/decoder so controller needs zero extra npm deps.
function sendWsJson(socket, obj) {
  if (socket.destroyed) return;
  const payload = Buffer.from(JSON.stringify(obj), 'utf8');
  let header;
  if (payload.length < 126) {
    header = Buffer.from([0x81, payload.length]);
  } else if (payload.length < 65536) {
    header = Buffer.alloc(4);
    header[0] = 0x81;
    header[1] = 126;
    header.writeUInt16BE(payload.length, 2);
  } else {
    header = Buffer.alloc(10);
    header[0] = 0x81;
    header[1] = 127;
    header.writeBigUInt64BE(BigInt(payload.length), 2);
  }
  socket.write(Buffer.concat([header, payload]));
}

function attachWsClient(socket, initialHead = null) {
  let buffer = initialHead && initialHead.length ? Buffer.from(initialHead) : Buffer.alloc(0);
  let busyFrame = false;
  let closed = false;
  let awaitingAck = false;

  const pushFrame = async () => {
    if (closed || busyFrame || awaitingAck || !page) return;
    busyFrame = true;
    try {
      const frame = await captureFrame();
      if (frame && !closed) {
        awaitingAck = true;
        sendWsJson(socket, frame);
      }
    } catch {
      // Ignore screenshot transient errors during navigation
    } finally {
      busyFrame = false;
    }
  };

  sendWsJson(socket, {
    type: 'status',
    stage,
    verified: lastVerification.verified,
    verification: lastVerification,
    viewport,
  });
  void pushFrame();

  const timer = setInterval(() => {
    if (!awaitingAck) void pushFrame();
  }, 400);

  socket.on('data', (chunk) => {
    buffer = Buffer.concat([buffer, chunk]);
    while (buffer.length >= 2) {
      const opcode = buffer[0] & 0x0f;
      const masked = (buffer[1] & 0x80) !== 0;
      let payloadLen = buffer[1] & 0x7f;
      let offset = 2;
      if (payloadLen === 126) {
        if (buffer.length < 4) return;
        payloadLen = buffer.readUInt16BE(2);
        offset = 4;
      } else if (payloadLen === 127) {
        if (buffer.length < 10) return;
        payloadLen = Number(buffer.readBigUInt64BE(2));
        offset = 10;
      }
      if (payloadLen > MAX_CLIENT_MSG_BYTES) {
        socket.destroy();
        return;
      }
      const maskLen = masked ? 4 : 0;
      if (buffer.length < offset + maskLen + payloadLen) return;
      const maskKey = masked ? buffer.subarray(offset, offset + 4) : null;
      offset += maskLen;
      const data = Buffer.from(buffer.subarray(offset, offset + payloadLen));
      buffer = buffer.subarray(offset + payloadLen);

      if (maskKey) {
        for (let i = 0; i < data.length; i += 1) {
          data[i] ^= maskKey[i % 4];
        }
      }
      if (opcode === 0x8) {
        socket.end();
        return;
      }
      if (opcode === 0x9) {
        // RFC 6455 Pong must echo the Ping payload bytes (bounded to <=125 bytes per spec).
        const pongPayload = data.subarray(0, 125);
        socket.write(Buffer.concat([Buffer.from([0x8a, pongPayload.length]), pongPayload]));
        continue;
      }
      if (opcode === 0x1) {
        try {
          const msg = JSON.parse(data.toString('utf8'));
          if (msg.type === 'ack') {
            awaitingAck = false;
            continue;
          }
          if (msg.type === 'ping') {
            sendWsJson(socket, { type: 'pong', ts: msg.ts });
            continue;
          }
          void handleInputMessage(msg)
            .then(async (shouldRepaint) => {
              awaitingAck = false;
              if (msg.type === 'verify' || msg.type === 'reload' || msg.type === 'navigate') {
                sendWsJson(socket, {
                  type: 'status',
                  stage: lastVerification.verified ? 'app_verified' : 'viewer_ready',
                  verified: lastVerification.verified,
                  verification: lastVerification,
                  viewport,
                });
              }
              if (shouldRepaint) {
                await page?.waitForTimeout(80);
                await pushFrame();
              }
            })
            .catch((err) => {
              sendWsJson(socket, { type: 'error', message: String(err?.message || err).slice(0, 200) });
            });
        } catch {
          // Ignore malformed JSON
        }
      }
    }
  });

  const cleanup = () => {
    closed = true;
    clearInterval(timer);
  };
  socket.on('close', cleanup);
  socket.on('error', cleanup);
}

function authorized(req) {
  if (!VIEWER_SECRET) return false;
  const supplied = String(req.headers['x-briefmind-viewer-secret'] || '');
  if (Buffer.byteLength(supplied) !== Buffer.byteLength(VIEWER_SECRET)) return false;
  return crypto.timingSafeEqual(Buffer.from(supplied), Buffer.from(VIEWER_SECRET));
}

const server = http.createServer(async (req, res) => {
  if (!authorized(req)) {
    res.writeHead(403, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ error: 'Forbidden' }));
    return;
  }
  if (req.url === '/health') {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(
      JSON.stringify({
        ok: Boolean(page) && ['app_verified', 'viewer_ready'].includes(stage),
        stage,
        initElapsedMs: Date.now() - initStartedAt,
        error: lastError,
        verified: lastVerification.verified,
        verification: lastVerification,
        viewport,
      })
    );
    return;
  }
  if (req.url === '/verify' && req.method === 'POST') {
    const verification = await runVerification();
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ ok: true, verification }));
    return;
  }
  res.writeHead(404);
  res.end('Not found');
});

server.on('upgrade', (req, socket, head) => {
  if (!authorized(req) || !req.url?.startsWith('/viewer')) {
    socket.write('HTTP/1.1 403 Forbidden\r\n\r\n');
    socket.destroy();
    return;
  }
  const key = req.headers['sec-websocket-key'];
  if (!key) {
    socket.write('HTTP/1.1 400 Bad Request\r\n\r\n');
    socket.destroy();
    return;
  }
  const accept = crypto
    .createHash('sha1')
    .update(`${key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11`)
    .digest('base64');
  socket.write(
    'HTTP/1.1 101 Switching Protocols\r\n' +
      'Upgrade: websocket\r\n' +
      'Connection: Upgrade\r\n' +
      `Sec-WebSocket-Accept: ${accept}\r\n\r\n`
  );
  attachWsClient(socket, head);
});

server.listen(VIEWER_PORT, '0.0.0.0', async () => {
  console.log(`[briefmind-viewer] Listening on 0.0.0.0:${VIEWER_PORT} targeting ${TARGET_URL}`);
  try {
    await initBrowser();
    console.log(`[briefmind-viewer] Ready stage=${stage} verified=${lastVerification.verified}`);
  } catch (err) {
    stage = 'viewer_error';
    lastError = String(err?.message || err).slice(0, 300);
    console.error('[briefmind-viewer] Failed to initialize Chromium:', lastError);
  }
});

process.on('SIGTERM', async () => {
  try {
    await browser?.close();
  } catch {}
  process.exit(0);
});
