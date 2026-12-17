from __future__ import annotations

from fastapi import APIRouter, Depends

from application.services.site_update_application_service import (
    SiteUpdateApplicationService,
)
from presentation.api.dependencies import (
    get_site_update_application_service,
    require_admission_data,
)

router = APIRouter(prefix="/site-updates", tags=["site-updates"])


@router.get("", dependencies=[Depends(require_admission_data)])
def list_site_updates(
    service: SiteUpdateApplicationService = Depends(
        get_site_update_application_service
    ),
) -> list[dict[str, object]]:
    return service.list_updates()


@router.get("/{update_id}/download", dependencies=[Depends(require_admission_data)])
def site_update_download(
    update_id: int,
    service: SiteUpdateApplicationService = Depends(
        get_site_update_application_service
    ),
) -> dict[str, object]:
    """Возвращает файл обновления сайта."""
    return service.download_png(update_id)
