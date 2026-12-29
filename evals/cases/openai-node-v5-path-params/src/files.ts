import OpenAI from "openai";

const client = new OpenAI();

export function status(storeId: string, fileId: string) {
  return client.vectorStores.files.retrieve(storeId, fileId);
}

export function fixed() {
  return client.vectorStores.files.retrieve("vs_123", "file_456");
}

export function text(store: { id: string }, fileId: string) {
  return client.vectorStores.files.content(store.id, `file_${fileId}`);
}

export function patient(storeId: string, fileId: string) {
  return client.vectorStores.files.retrieve(storeId, fileId, { timeout: 5000 });
}

export function spread(ids: [string, string]) {
  return client.vectorStores.files.retrieve(...ids);
}
