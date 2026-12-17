"""HTTP client for category-related endpoints."""

from typing import Dict, Any, List, Optional
from .base import BackendError, BaseClient


class CategoryClient(BaseClient):
    """Client for category management endpoints."""

    async def get_categories(self, user_id: int) -> List[Dict[str, Any]]:
        """
        Get all categories for a user (owned and shared).

        Args:
            user_id: User ID to fetch categories for

        Returns:
            List of category dictionaries with fields such as:
            - category_id: int
            - name: str
            - description: str
            - is_shared / owner_id / permission_level
        """
        token = await self._get_user_token(user_id)
        return list(await self._get("/categories", token) or [])

    async def get_category(self, user_id: int, category_id: int) -> Dict[str, Any]:
        """
        Get a single category visible to the user.

        Raises:
            BackendError: 404 if the user has no category with that id
        """
        for category in await self.get_categories(user_id):
            if category.get("category_id") == category_id:
                return category
        raise BackendError(404, f"Category {category_id} not found")

    async def create_category(
        self,
        user_id: int,
        name: str,
        description: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Create a new category.

        Args:
            user_id: User ID to create category for
            name: Category name
            description: Optional category description

        Returns:
            {"category_id": int, "status_code": 201}
        """
        token = await self._get_user_token(user_id)
        data = {"name": name}
        if description:
            data["description"] = description

        return await self._post("/categories", token, json=data)

    async def update_category(
        self,
        user_id: int,
        category_id: int,
        name: Optional[str] = None,
        description: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Update an existing category by ID.

        The backend route is PUT /categories/id/{category_id} (PUT /categories/{x}
        expects the category *name*) and it replaces both name and description, so
        the field that is not being changed is filled in with its current value.

        Args:
            user_id: User ID
            category_id: Category ID to update
            name: New category name (optional)
            description: New description (optional)

        Returns:
            Backend response with the updated category
        """
        current = await self.get_category(user_id, category_id)
        data = {
            "name": name if name is not None else current.get("name"),
            "description": description if description is not None else current.get("description"),
        }
        token = await self._get_user_token(user_id)
        return await self._put(f"/categories/id/{category_id}", token, json=data)

    async def delete_category(self, user_id: int, category_id: int) -> Dict[str, Any]:
        """
        Delete a category by ID together with all its tasks (owner only).

        Args:
            user_id: User ID
            category_id: Category ID to delete

        Returns:
            Deletion confirmation
        """
        token = await self._get_user_token(user_id)
        return await self._delete(f"/categories/id/{category_id}", token)


# Global client instance
category_client = CategoryClient()
