// Node harness that drives the generated OpenCode BGM plugin with mock events.
//
// argv[2] = plugin module path, argv[3] = JSON steps file. The fake bgm
// executable records each invocation in $BGM_LOG. Steps push an event into
// the plugin's subscription stream, move the plugin's clock forward
// ({ advance: ms }, which also fires its intervals once), let another tool change
// the music behind the plugin's back ({ external: call }), or assert the accumulated calls
// ({ expect }) or how often bgm was launched, no-ops included ({ launches: count }).
import fs from "node:fs";

let clockOffset = 0;
const realNow = Date.now;
Date.now = () => realNow() + clockOffset;

const intervals = [];
globalThis.setInterval = (callback) => intervals.push(callback);

const pluginModule = await import(process.argv[2]);
const plugin = pluginModule.default;
const steps = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const logPath = process.env.BGM_LOG;

const queue = [];
let wake = null;
const iterable = {
  [Symbol.asyncIterator]() {
    return {
      async next() {
        while (queue.length === 0) {
          await new Promise((resolve) => (wake = resolve));
        }
        return { value: queue.shift(), done: false };
      },
    };
  },
};

const ctx = {
  location: { directory: "/work/proj" },
  event: { subscribe: () => iterable },
};

await plugin.setup(ctx);

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const calls = () => {
  try {
    return fs.readFileSync(logPath, "utf8").split("\n").filter(Boolean);
  } catch {
    return [];
  }
};
const same = (a, b) => a.length === b.length && a.every((value, index) => value === b[index]);

for (const step of steps) {
  if (step.advance) {
    // Let the plugin consume every pushed event at the current time first.
    while (queue.length > 0) await sleep(5);
    await sleep(50);
    clockOffset += step.advance;
    for (const callback of intervals) callback();
    continue;
  }
  if (step.push) {
    queue.push(step.push);
    if (wake) {
      const resolve = wake;
      wake = null;
      resolve();
    }
    continue;
  }
  if (step.external) {
    while (queue.length > 0) await sleep(5);
    await sleep(50);
    fs.appendFileSync(logPath, `${step.external}\n`);
    continue;
  }
  if (step.launches) {
    while (queue.length > 0) await sleep(5);
    await sleep(250);
    const launched = fs.readFileSync(`${logPath}.raw`, "utf8").split("\n").filter(Boolean).length;
    if (launched !== step.launches) {
      console.error(JSON.stringify({ expectedLaunches: step.launches, launched }));
      process.exit(1);
    }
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
