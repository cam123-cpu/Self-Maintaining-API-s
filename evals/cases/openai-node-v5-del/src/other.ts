interface Cache {
  del(key: string): Promise<number>;
}

interface Router {
  del(path: string, handler: () => void): void;
}

export async function forget(redis: Cache, key: string) {
  await redis.del(key);
}

export function routes(router: Router) {
  router.del("/files/:id", () => undefined);
}

class Files {
  del(id: string) {
    return id;
  }
}

const files = new Files();
export const gone = files.del("file_1");

export const help = "client.files.del(fileId)";

export function drop(items: Map<string, string>, id: string) {
  return items.delete(id);
}
