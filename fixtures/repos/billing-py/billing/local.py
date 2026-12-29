class Book:
    def retrieve(self, customer: str) -> str:
        return customer.upper()


def initials(name: str) -> str:
    return Book().retrieve(customer=name)[:2]
