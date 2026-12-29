import OpenAI from "openai";

/** Räumt alte Dateien auf 🧹 */
export async function sweep(client: OpenAI, fileIds: string[]): Promise<string[]> {
  const gone: string[] = [];
  for (const id of fileIds) {
    const result = await client.files.del(id); // 🗑️ endgültig
    if (result.deleted) gone.push(result.id);
  }
  return gone;
}

export async function isReady(client: OpenAI, storeId: string, fileId: string): Promise<boolean> {
  const file = await client.vectorStores.files.retrieve(storeId, fileId);
  return file.status === "completed";
}

export async function detach(client: OpenAI, storeId: string, fileId: string): Promise<void> {
  await client.vectorStores.files.del(storeId, fileId);
}
