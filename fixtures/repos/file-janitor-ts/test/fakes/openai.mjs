// A stand-in for the SDK. It takes the old and the new form of each call and refuses any mix of them.
import assert from "node:assert/strict";

function ids(first, second) {
  const [file, store] = typeof second === "string" ? [second, first] : [first, second.vector_store_id];
  assert.match(file, /^file_/);
  assert.match(store, /^vs_/);
  return { file, store };
}

export default class OpenAI {
  detached = [];

  get files() {
    const remove = async (id) => ({ id, deleted: id !== "file_locked" });
    return { del: remove, delete: remove };
  }

  get vectorStores() {
    const remove = async (first, second) => this.detached.push(ids(first, second));
    const retrieve = async (first, second) => ({ id: ids(first, second).file, status: "completed" });
    return { files: { del: remove, delete: remove, retrieve } };
  }
}
