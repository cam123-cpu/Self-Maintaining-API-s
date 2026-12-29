// Stand-in for tests, not the real package. Signatures follow the published openai 4.104.0, read on 2026-12-28.
import { Files } from "./resources/files";
import { Models } from "./resources/models";
import { VectorStores } from "./resources/vector-stores/vector-stores";

export declare class OpenAI {
  constructor(options?: { apiKey?: string; baseURL?: string });
  files: Files;
  models: Models;
  vectorStores: VectorStores;
}

export default OpenAI;
