import OpenAI from "openai";

class Drive {
  readonly files = { retrieve: (folder: string, file: string) => `${folder}/${file}` };
}

const drive = new Drive();

export const local = drive.files.retrieve("vs_123", "file_456");

export function all(client: OpenAI, storeId: string) {
  return client.vectorStores.files.list(storeId);
}

export function plain(client: OpenAI, fileId: string) {
  return client.files.retrieve(fileId);
}

export const help = "client.vectorStores.files.retrieve(storeId, fileId)";

export function retrieve(storeId: string, fileId: string) {
  return [fileId, storeId];
}

export const pair = retrieve("vs_123", "file_456");
