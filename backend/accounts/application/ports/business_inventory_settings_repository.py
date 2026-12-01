from typing import Protocol


class BusinessInventorySettingsRepository(Protocol):
    """Persistence contract for reading and changing one business inventory setting."""

    def get_inventory_enabled(self, *, business_id: int) -> bool | None:
        """Return the setting for the selected business, or None when absent."""
        ...

    def set_inventory_enabled(self, *, business_id: int, enabled: bool) -> bool:
        """Update the selected business and return whether it exists."""
        ...
