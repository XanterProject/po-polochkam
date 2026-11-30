// Мини-фреймворк тестов: test(name, fn), assertEq(a, b); итог — в <pre id="results">.
const tests = [];

export function test(name, fn) {
  tests.push({ name, fn });
}

export function assertEq(a, b, msg = "") {
  const sa = JSON.stringify(a);
  const sb = JSON.stringify(b);
  if (sa !== sb) throw new Error(`${msg ? msg + ": " : ""}ожидалось ${sb}, получено ${sa}`);
}

export async function runAll() {
  const failures = [];
  for (const t of tests) {
    try {
      await t.fn();
    } catch (e) {
      failures.push(`${t.name}: ${e && e.message ? e.message : e}`);
    }
  }
  const n = tests.length;
  const head = failures.length ? `FAIL (${failures.length} of ${n})` : `ALL PASS (${n})`;
  const out = document.getElementById("results");
  out.textContent = [...failures.map((f) => "FAILED " + f), head].join("\n");
  return failures.length === 0;
}
