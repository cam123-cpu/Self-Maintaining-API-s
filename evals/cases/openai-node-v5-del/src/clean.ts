import OpenAI from "openai";

const client = new OpenAI();

export async function removeFile(fileId: string) {
  return client.files.del(fileId);
}

export async function removeModel(model: string) {
  const { deleted } = await client.models.del(model);
  return deleted;
}

export class Store {
  constructor(private readonly openai: OpenAI) {}

  drop(storeId: string) {
    return this.openai.vectorStores.del(storeId);
  }

  detach(storeId: string, fileId: string) {
    return this.openai.vectorStores.files.del(storeId, fileId);
  }
}

export function removeBy(name: "del", fileId: string) {
  return client.files[name](fileId);
}
