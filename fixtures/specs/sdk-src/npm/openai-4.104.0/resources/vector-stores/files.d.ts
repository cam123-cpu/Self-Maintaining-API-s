export interface VectorStoreFile {
  id: string;
  status: string;
}

export declare class Files {
  retrieve(vectorStoreId: string, fileId: string, options?: { timeout?: number }): Promise<VectorStoreFile>;
  content(vectorStoreId: string, fileId: string, options?: { timeout?: number }): Promise<string[]>;
  del(vectorStoreId: string, fileId: string, options?: { timeout?: number }): Promise<{ id: string; deleted: boolean }>;
  list(vectorStoreId: string): Promise<VectorStoreFile[]>;
}
