import { test, assertEq } from "./harness.js";
import { connect } from "../ws.js";

function setup() {
  const instances = [];
  class FakeWS {
    constructor(url) {
      this.url = url;
      this.sent = [];
      instances.push(this);
    }
    send(s) { this.sent.push(JSON.parse(s)); }
    serverSend(o) { this.onmessage({ data: JSON.stringify(o) }); }
    serverClose() { this.onclose({}); }
  }
  const timers = [];
  const conn = connect({
    url: "ws://x/ws",
    WebSocketImpl: FakeWS,
    setTimeout: (fn, ms) => timers.push({ fn, ms }),
  });
  return { conn, instances, timers };
}
const snap = { type: "snapshot", settings: {}, groups: [], files: [], tags: [], links: [], scan: {} };

test("ws send resolves on ack and rejects on error by req", async () => {
  const { conn, instances } = setup();
  const ws = instances[0];
  ws.serverSend(snap);
  const p1 = conn.send("group.create", { name: "a" });
  const p2 = conn.send("group.create", { name: "b" });
  assertEq(ws.sent.map((m) => m.type), ["group.create", "group.create"]);
  const [r1, r2] = ws.sent.map((m) => m.req);
  ws.serverSend({ type: "error", req: r2, message: "плохо" });
  ws.serverSend({ type: "ack", req: r1 });
  assertEq((await p1).type, "ack");
  let err = null;
  try { await p2; } catch (e) { err = e.message; }
  assertEq(err, "плохо");
});

test("ws payload cannot override type", () => {
  const { conn, instances } = setup();
  instances[0].serverSend(snap);
  conn.send("a.b", { type: "evil" }).catch(() => {});
  assertEq(instances[0].sent[0].type, "a.b");
});

test("ws reconnect delays 1000 2000 5000 5000", () => {
  const { instances, timers } = setup();
  for (let i = 0; i < 4; i++) {
    instances[instances.length - 1].serverClose();
    timers[timers.length - 1].fn();
  }
  assertEq(timers.map((t) => t.ms), [1000, 2000, 5000, 5000]);
  assertEq(instances.length, 5);
});

test("ws queues sends until snapshot after reconnect, then flushes", () => {
  const { conn, instances, timers } = setup();
  instances[0].serverSend(snap);
  instances[0].serverClose();
  timers[0].fn();
  const ws2 = instances[1];
  conn.send("scan.now").catch(() => {});
  assertEq(ws2.sent.length, 0);
  ws2.serverSend(snap);
  assertEq(ws2.sent.map((m) => m.type), ["scan.now"]);
});

test("ws pending requests rejected on close", async () => {
  const { conn, instances } = setup();
  instances[0].serverSend(snap);
  const p = conn.send("scan.now");
  instances[0].serverClose();
  let err = null;
  try { await p; } catch (e) { err = e.message; }
  assertEq(err !== null, true);
});

test("ws resolves stat, dirsize and debug answers by req", async () => {
  const { conn, instances } = setup();
  const ws = instances[0];
  ws.serverSend(snap);
  const p1 = conn.send("shell.stat", { file_id: 1 });
  const p2 = conn.send("shell.dirsize", { file_id: 1 });
  const p3 = conn.send("debug.info");
  const [r1, r2, r3] = ws.sent.map((m) => m.req);
  ws.serverSend({ type: "debug", req: r3, schema_version: 2 });
  ws.serverSend({ type: "dirsize", req: r2, size: 5, files: 1, dirs: 0 });
  ws.serverSend({ type: "stat", req: r1, name: "a" });
  assertEq([(await p1).name, (await p2).size, (await p3).schema_version], ["a", 5, 2]);
});

test("ws stop(): no reconnect after close and no close event", () => {
  const { conn, instances, timers } = setup();
  let closes = 0;
  conn.on("close", () => closes++);
  instances[0].serverSend(snap);
  conn.stop();
  instances[0].serverClose();
  assertEq(timers.length, 0);
  assertEq(closes, 0);
  assertEq(instances.length, 1);
});

test("ws stop() cancels an already scheduled reconnect", () => {
  const { conn, instances, timers } = setup();
  instances[0].serverSend(snap);
  instances[0].serverClose();
  assertEq(timers.length, 1);
  conn.stop();
  timers[0].fn();
  assertEq(instances.length, 1);
});
