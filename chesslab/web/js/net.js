import { tr } from './i18n.js';
// Talking to the server: REST helper and a reconnecting WebSocket with request/response support.

export async function api(method, path, body) {
  const opts = { method, credentials: 'same-origin', headers: {} };
  if (body instanceof Blob) {
    opts.headers['Content-Type'] = body.type;
    opts.body = body;
  } else if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  let data = null;
  const text = await res.text();
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    const err = new Error(tr((data && data.error) || res.statusText));
    err.status = res.status;
    err.code = data && data.code;
    throw err;
  }
  return data;
}

export class Socket {
  constructor(url) {
    this.url = url;
    this.handlers = new Map();
    this.queue = [];
    this.pending = new Map();
    this.nextId = 1;
    this.backoff = 500;
    this.open = false;
    this.connect();
  }

  connect() {
    const ws = new WebSocket(this.url);
    this.ws = ws;
    ws.onopen = () => {
      this.open = true;
      this.backoff = 500;
      const queued = this.queue;
      this.queue = [];
      for (const msg of queued) ws.send(msg);
      this.emit('open', {});
    };
    ws.onmessage = (event) => {
      let msg;
      try { msg = JSON.parse(event.data); } catch { return; }
      if (msg.re !== undefined && this.pending.has(msg.re)) {
        const { resolve, reject, timer } = this.pending.get(msg.re);
        this.pending.delete(msg.re);
        clearTimeout(timer);
        if (msg.t === 'error') {
          const err = new Error(tr(msg.message));
          err.code = msg.code;
          reject(err);
        } else {
          resolve(msg);
        }
        if (msg.t !== 'eval' && msg.t !== 'evalDone') return;
      }
      this.emit(msg.t, msg);
    };
    ws.onclose = () => {
      if (ws !== this.ws) return;
      const wasOpen = this.open;
      this.open = false;
      if (wasOpen) this.emit('close', {});
      setTimeout(() => this.connect(), this.backoff);
      this.backoff = Math.min(this.backoff * 2, 10000);
    };
  }

  // Reconnect (e.g. after login/logout so the server sees the new session cookie).
  reconnect() {
    this.open = false;
    this.backoff = 100;
    try { this.ws.close(); } catch { /* ignore */ }
  }

  send(msg) {
    const data = JSON.stringify(msg);
    if (this.open && this.ws.readyState === WebSocket.OPEN) this.ws.send(data);
    else this.queue.push(data);
  }

  request(msg, timeout = 15000) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(tr('нет ответа от сервера')));
      }, timeout);
      this.pending.set(id, { resolve, reject, timer });
      this.send({ ...msg, id });
    });
  }

  on(type, fn) {
    if (!this.handlers.has(type)) this.handlers.set(type, new Set());
    this.handlers.get(type).add(fn);
    return () => this.handlers.get(type).delete(fn);
  }

  // Run fn now if connected, and again on every reconnect. Returns an unsubscribe function.
  onOpen(fn) {
    if (this.open) fn();
    return this.on('open', fn);
  }

  emit(type, msg) {
    for (const fn of this.handlers.get(type) || []) {
      try { fn(msg); } catch (e) { console.error(e); }
    }
    if (type !== '*') for (const fn of this.handlers.get('*') || []) {
      try { fn(msg); } catch (e) { console.error(e); }
    }
  }
}
