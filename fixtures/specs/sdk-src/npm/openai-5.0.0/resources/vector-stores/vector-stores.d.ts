import { Files } from "./files";

export interface VectorStoreDeleted {
  id: string;
  deleted: boolean;
}

export declare class VectorStores {
  files: Files;
  delete(vectorStoreId: string): Promise<VectorStoreDeleted>;
}
