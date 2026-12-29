export interface FileObject {
  id: string;
  filename: string;
}

export interface FileDeleted {
  id: string;
  deleted: boolean;
}

export declare class Files {
  retrieve(fileId: string): Promise<FileObject>;
  delete(fileId: string): Promise<FileDeleted>;
}
