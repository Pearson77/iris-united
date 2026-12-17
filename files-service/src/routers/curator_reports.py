"""Trusted service-only report renderer. No browser/user entry point."""
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from src.dependencies import require_internal_token
from src.services.curator_report_storage import store_report, ReportStorageError

router = APIRouter(prefix='/internal/files', dependencies=[Depends(require_internal_token)])


@router.post('/curator-report')
async def curator_report(file: UploadFile = File(...), target_share_url: str = Form(...),
                         filename: str = Form(...), fingerprint: str = Form(...)):
    content = await file.read(2_000_001)
    if len(content) > 2_000_000:
        raise HTTPException(413, 'Форма подтверждения слишком велика')
    try:
        return await store_report(content, target_share_url=target_share_url, filename=filename, fingerprint=fingerprint)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ReportStorageError as exc:
        raise HTTPException(503, str(exc)) from exc
