export interface VectorStoreFile {
  id: string;
  status: string;
}

export declare class Files {
  retrieve(fileId: string, params: { vector_store_id: string }, options?: { timeout?: number }): Promise<VectorStoreFile>;
  content(fileId: string, params: { vector_store_id: string }, options?: { timeout?: number }): Promise<string[]>;
  delete(fileId: string, params: { vector_store_id: string }, options?: { timeout?: number }): Promise<{ id: string; deleted: boolean }>;
  list(vectorStoreId: string): Promise<VectorStoreFile[]>;
}
