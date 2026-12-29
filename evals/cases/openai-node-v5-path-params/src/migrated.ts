import OpenAI from "openai";

export function status(client: OpenAI, storeId: string, fileId: string) {
  return client.vectorStores.files.retrieve(fileId, { vector_store_id: storeId });
}
