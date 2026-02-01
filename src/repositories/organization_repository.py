from src.domain.enums.organization import OrganizationTypeEnum
from src.models.models import Organization
from src.repositories.base_repository import BaseRepository


class OrganizationRepository(BaseRepository[Organization]):
    model = Organization

    def get_by_id_and_type(
        self, 
        id: int, 
        type: OrganizationTypeEnum
    ) -> Organization:
        """
        Fetch a single organization by its ID and type.

        Args:
            organization_id (int): The organization's ID
            org_type (OrganizationTypeEnum): The organization's type

        Returns:
            Optional[Organization]: The organization matching both criteria, or None
        """
       
    
        def action():
            return (
                self.db.query(Organization)
                .filter(
                    Organization.id == id,
                    Organization.type == type
                )
                .one()
            )
        return self._execute(action)
