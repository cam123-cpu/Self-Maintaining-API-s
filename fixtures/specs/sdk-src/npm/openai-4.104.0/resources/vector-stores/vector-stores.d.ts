import { Files } from "./files";

export interface VectorStoreDeleted {
  id: string;
  deleted: boolean;
}

export declare class VectorStores {
  files: Files;
  del(vectorStoreId: string): Promise<VectorStoreDeleted>;
}
