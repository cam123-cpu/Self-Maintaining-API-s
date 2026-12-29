// A reporter for `node --test`. It runs in the parent process, away from the tests, and writes one JSON
// object per finished test. `path` holds the names from the outermost suite to the test itself.

export default async function* report(source) {
  const open = [];
  for await (const { type, data } of source) {
    if (type === "test:start") {
      open.length = data.nesting;
      open.push(data.name);
    } else if (type === "test:pass" || type === "test:fail") {
      // A test that is expected to fail shows nothing, although Node reports it as a pass.
      const skipped = [data.skip, data.todo, data.expectFailure].some((mark) => mark !== undefined);
      yield `${JSON.stringify({
        file: data.file ?? null,
        path: [...open.slice(0, data.nesting), data.name],
        suite: data.details?.type === "suite",
        status: skipped ? "skipped" : type === "test:pass" ? "passed" : "failed",
      })}\n`;
    }
  }
}
