"""UI package — re-exports."""

from .embeds import (
    success_embed, error_embed, warning_embed, info_embed,
    vps_embed, list_embed, stats_embed,
)
from .views import VPSManagementView
from .modals import TransferVPSModal, BanUserModal

__all__ = [
    "success_embed", "error_embed", "warning_embed", "info_embed",
    "vps_embed", "list_embed", "stats_embed",
    "VPSManagementView",
    "TransferVPSModal", "BanUserModal",
]
