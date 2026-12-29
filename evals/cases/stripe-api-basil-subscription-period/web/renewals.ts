export async function renewsAt(id: string, key: string) {
  const response = await fetch(`https://api.stripe.com/v1/subscriptions/${id}`, {
    headers: { Authorization: `Bearer ${key}` },
  });
  const subscription = await response.json();
  return { from: subscription.current_period_start, to: subscription["current_period_end"] };
}
