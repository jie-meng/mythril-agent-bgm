// Node harness that drives the generated Pi BGM extension with a mock pi API.
//
// argv[2] = extension module path, argv[3] = JSON steps file. The fake bgm
// executable records each invocation in $BGM_LOG. Steps invoke an extension
// handler (`event`) or an event-bus listener (`bus`), or assert the
// accumulated bgm calls (`expect`).
import fs from "node:fs";

const extensionModule = await import(process.argv[2]);
const extension = extensionModule.default;
const steps = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const logPath = process.env.BGM_LOG;

const handlers = new Map();
const busHandlers = new Map();
const subscribe = (target, name, handler) => {
  const list = target.get(name) ?? [];
  list.push(handler);
  target.set(name, list);
  return () => {
    const index = list.indexOf(handler);
    if (index >= 0) list.splice(index, 1);
  };
};

const pi = {
  on(name, handler) {
    return subscribe(handlers, name, handler);
  },
};

if (process.env.PI_HARNESS_NO_EVENTS !== "1") {
  pi.events = {
    on(name, handler) {
      return subscribe(busHandlers, name, handler);
    },
    emit(name, data) {
      for (const handler of [...(busHandlers.get(name) ?? [])]) {
        handler(data);
      }
    },
  };
}

extension(pi);

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const calls = () => {
  try {
    return fs.readFileSync(logPath, "utf8").split("\n").filter(Boolean);
  } catch {
    return [];
  }
};
const same = (a, b) => a.length === b.length && a.every((value, index) => value === b[index]);

const fire = async (source, name, data) => {
  for (const handler of [...(source.get(name) ?? [])]) {
    await handler(data);
  }
};

for (const step of steps) {
  if (step.event) {
    await fire(handlers, step.event, step.data ?? {});
    continue;
  }
  if (step.bus) {
    await fire(busHandlers, step.bus, step.data ?? {});
    continue;
  }
  if (step.expect) {
    const deadline = Date.now() + 3000;
    while (!same(calls(), step.expect) && Date.now() < deadline) await sleep(10);
    await sleep(step.settle ?? 150);
    const actual = calls();
    if (!same(actual, step.expect)) {
      console.error(JSON.stringify({ expected: step.expect, actual }));
      process.exit(1);
    }
  }
}

process.exit(0);
