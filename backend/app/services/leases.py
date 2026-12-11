from app.interfaces.storage import LeaseRepository
from app.models.lease import Lease


class LeaseService:
    def __init__(self, repository: LeaseRepository):
        self.repository = repository

    def get_demo(self, reference: str) -> Lease | None:
        if not reference.startswith('DEMO-'):
            return None
        return self.repository.get(reference)
