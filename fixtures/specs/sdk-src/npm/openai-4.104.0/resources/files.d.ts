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
  del(fileId: string): Promise<FileDeleted>;
}
