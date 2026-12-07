// Соединение с сервером: req/ack, подписки, автопереподключение 1→2→5 с.
const DELAYS = [1000, 2000, 5000];
// сообщения, которыми сервер отвечает на запрос с тем же req
const ANSWERS = new Set(["ack", "error", "picked", "stat", "dirsize", "debug", "debug.errors", "bases"]);

export function connect(opts = {}) {
  const url = opts.url || `ws://${location.host}/ws`;
  const WS = opts.WebSocketImpl || WebSocket;
  const setTimeoutFn = opts.setTimeout || ((fn, ms) => setTimeout(fn, ms));
  const handlers = new Map();
  const pending = new Map();
  let queue = [];
  let ws = null;
  let ready = false; // открыто и получен snapshot
  let attempt = 0;
  let reqId = 0;
  let stopped = false; // после stop() не переподключаемся

  const emit = (type, msg) => {
    for (const fn of handlers.get(type) || []) {
      try {
        fn(msg);
      } catch (e) {
        console.error(e);
        if (type !== "fatal") emit("fatal", { message: String(e && e.message ? e.message : e) });
      }
    }
  };
  const raw = (type, payload, req) => ws.send(JSON.stringify({ ...payload, type, req }));

  function open() {
    if (stopped) return;
    ws = new WS(url);
    ws.onopen = () => emit("open", {});
    ws.onmessage = (ev) => {
      let msg;
      try {
        msg = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (msg.type === "snapshot") {
        attempt = 0;
        emit("snapshot", msg);
        ready = true;
        const q = queue;
        queue = [];
        for (const it of q) raw(it.type, it.payload, it.req);
        return;
      }
      if (ANSWERS.has(msg.type) && pending.has(msg.req)) {
        const p = pending.get(msg.req);
        pending.delete(msg.req);
        if (msg.type === "error") p.reject(new Error(msg.message));
        else p.resolve(msg);
      }
      emit(msg.type, msg);
    };
    ws.onclose = () => {
      ready = false;
      for (const p of pending.values()) p.reject(new Error("Соединение потеряно"));
      pending.clear();
      queue = [];
      if (stopped) return;
      emit("close", { attempt });
      const d = DELAYS[Math.min(attempt, DELAYS.length - 1)];
      attempt++;
      setTimeoutFn(open, d);
    };
    ws.onerror = () => {};
  }
  open();

  return {
    // Промис несёт номер запроса в .req (чтобы сопоставить промежуточные сообщения вроде expand_wait).
    send(type, payload = {}) {
      const req = ++reqId;
      const p = new Promise((resolve, reject) => {
        pending.set(req, { resolve, reject });
        if (ready) raw(type, payload, req);
        else queue.push({ type, payload, req });
      });
      p.req = req;
      return p;
    },
    on(type, fn) {
      if (!handlers.has(type)) handlers.set(type, new Set());
      handlers.get(type).add(fn);
    },
    isReady: () => ready,
    // Конец работы (программа выключена): новых попыток соединения не будет.
    stop() {
      stopped = true;
      try {
        if (ws) ws.close();
      } catch {
        // уже закрыт
      }
    },
  };
}
