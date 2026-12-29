export interface Line {
  name: string;
  cents: number;
  source: string;
}

export function line(name: string, cents: number, source = "kitchen"): Line {
  return { name, cents, source };
}

export function fee(order: { fee: number }): number {
  return order.fee;
}
