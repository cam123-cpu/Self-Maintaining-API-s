export const shelf = {
  files: {
    del: (id: string) => `removed ${id}`,
    retrieve: (folder: string, id: string) => `${folder}/${id}`,
  },
};

export function tidy(id: string): string[] {
  return [shelf.files.del(id), shelf.files.retrieve("übrig", id)];
}
