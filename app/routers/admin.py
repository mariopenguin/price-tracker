import tempfile
import uuid
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Request, Depends
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from starlette.background import BackgroundTask

from app.backup import PREFIX, copy_database
from app.database import get_db
from app.models import User, InviteCode
from app.dependencies import require_admin, templates

router = APIRouter()


@router.get("/admin", response_class=HTMLResponse)
async def admin_page(
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    users_r = await db.execute(select(User).order_by(User.created_at.desc()))
    users = users_r.scalars().all()

    codes_r = await db.execute(
        select(InviteCode).order_by(InviteCode.created_at.desc()).limit(20)
    )
    codes = codes_r.scalars().all()

    return templates.TemplateResponse(
        "admin.html",
        {"request": request, "user": admin, "users": users, "codes": codes},
    )


@router.post("/admin/invite")
async def create_invite(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    code = InviteCode(code=str(uuid.uuid4()), created_by=admin.id)
    db.add(code)
    await db.commit()
    return RedirectResponse(url="/admin", status_code=302)


@router.get("/admin/backup")
def download_backup(admin: User = Depends(require_admin)):
    """Descarga una copia recién hecha, para guardarla fuera de la Raspberry."""
    with tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False) as tmp:
        path = Path(tmp.name)
    try:
        copy_database(path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return FileResponse(
        path,
        filename=f"{PREFIX}{date.today().isoformat()}.sqlite3",
        media_type="application/vnd.sqlite3",
        background=BackgroundTask(path.unlink, missing_ok=True),
    )
