export class Cache {
  private readonly rows = new Map<string, string>();

  put(key: string, value: string): void {
    this.rows.set(key, value);
  }

  del(key: string): boolean {
    return this.rows.delete(key);
  }
}

export function forget(cache: Cache, key: string): boolean {
  return cache.del(key);
}
