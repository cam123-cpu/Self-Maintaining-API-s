const API = "https://api.acmepay.example/v1";
const HEADERS = { "AcmePay-Version": "2026-01-15" };

export async function charge(token: string, amount: number): Promise<string> {
  const response = await fetch(`${API}/payments`, {
    method: "POST",
    headers: HEADERS,
    body: JSON.stringify({ amount, source: token }),
  });
  return (await response.json()).id;
}

export async function feeFor(paymentId: string): Promise<number> {
  const response = await fetch(`${API}/payments/${paymentId}`, { headers: HEADERS });
  const payment = await response.json();
  return payment.fee;
}

export async function createLink(amount: number, seconds: number): Promise<string> {
  const response = await fetch(`${API}/payment-links`, {
    method: "POST",
    headers: HEADERS,
    body: JSON.stringify({ amount, expires_in: seconds }),
  });
  return (await response.json()).url;
}
