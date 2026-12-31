from typing import Literal

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import get_authenticated_user_id
from app.core.exceptions import error_response
from app.database import get_db
from app.services.category_admin import Conflict, publish, read, save
from app.services.management_service import ManagementService

router = APIRouter(prefix="/api/admin/categories", tags=["management"])


class ExistingStep(BaseModel, extra="forbid"):
    key: str = Field(min_length=1, max_length=102)


class NewStep(BaseModel, extra="forbid"):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=5000)


class EditedStep(NewStep):
    key: str = Field(min_length=1, max_length=102)


class Change(BaseModel):
    revision: str
    kind: Literal["node", "path", "create_path", "update_path", "mapping", "preview", "publish"]
    steps: list[ExistingStep | NewStep | EditedStep] = Field(default_factory=list, max_length=6)
    id: int | None = Field(default=None, gt=0)
    level: int = Field(default=1, ge=1, le=6)
    key: str = ""
    name: str = Field(default="", max_length=100)
    description: str = Field(default="", max_length=5000)
    keys: list[str] = Field(default_factory=list, max_length=500)
    confirmation: str = ""


@router.get("")
def categories(user_id: int = Depends(get_authenticated_user_id), db: Session = Depends(get_db)):
    ManagementService(db).authorize(user_id, admin=True)
    try:
        return read(db)[0]
    except ValueError as exc:
        return error_response(409, "CATEGORY_CONFIG", str(exc))


@router.post("")
def change(payload: Change, user_id: int = Depends(get_authenticated_user_id),
           db: Session = Depends(get_db), x_category_admin: str = Header(default="")):
    ManagementService(db).authorize(user_id, admin=True)
    if x_category_admin != "1":
        return error_response(403, "CATEGORY_ORIGIN", "管理画面から操作してください。")
    db.rollback()  # Start a fresh MySQL snapshot after acquiring the source row lock.
    try:
        state, blueprint = read(db, lock=True)
        ManagementService(db).authorize(user_id, admin=True)
        if state["revision"] != payload.revision:
            raise Conflict("他の管理者が変更しました。再読み込みして内容を確認してください。")
        if payload.kind in ("preview", "publish"):
            if payload.kind == "publish" and not payload.confirmation:
                raise Conflict("先に差分を確認してください。")
            return publish(state, blueprint, payload.confirmation if payload.kind == "publish" else "")
        updated = save(db, state, payload)
        db.commit()
        return updated
    except Conflict as exc:
        return error_response(409, "CATEGORY_CONFLICT", str(exc))
    except ValueError as exc:
        return error_response(400, "CATEGORY_INPUT", str(exc))
    except IntegrityError:
        return error_response(409, "CATEGORY_DUPLICATE", "分類の重複や参照先を確認してください。")
    finally:
        db.rollback()
