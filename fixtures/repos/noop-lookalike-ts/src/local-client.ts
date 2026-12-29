/** An in-memory ledger that happens to have the same method names as the AcmePay SDK. */
export function createClient() {
  const rows = new Map<string, string>();
  return {
    refunds: {
      del: (id: string) => rows.delete(id),
      retrieve: (payment: string, id: string) => rows.get(`${payment}/${id}`),
    },
  };
}
