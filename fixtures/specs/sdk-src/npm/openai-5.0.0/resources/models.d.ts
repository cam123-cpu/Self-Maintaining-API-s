export interface ModelDeleted {
  id: string;
  deleted: boolean;
}

export declare class Models {
  delete(model: string): Promise<ModelDeleted>;
}
