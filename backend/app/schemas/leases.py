from pydantic import BaseModel


class DemoLeaseResponse(BaseModel):
    reference: str
    balance_minor_units: int
    currency: str
    demo: bool
