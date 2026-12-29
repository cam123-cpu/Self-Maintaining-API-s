export interface ModelDeleted {
  id: string;
  deleted: boolean;
}

export declare class Models {
  del(model: string): Promise<ModelDeleted>;
}
