const directory = {
  customers: {
    retrieve: (id, options) => `${id}@${options.stripeAccount}`,
  },
};

export function entry(id) {
  return directory.customers.retrieve(id, { stripeAccount: "local" });
}
