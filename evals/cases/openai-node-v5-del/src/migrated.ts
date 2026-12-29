import OpenAI from "openai";

export async function removeFile(client: OpenAI, fileId: string) {
  return client.files.delete(fileId);
}
