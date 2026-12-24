"""A clinician's named overview filters (stored as the filter panel's URL query string)."""
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator
from sqlalchemy import delete, insert, select

from .. import db
from ..auth import audit, current_account, get_conn
from ..filters import OverviewFilter

router = APIRouter(prefix="/api/filters", tags=["filters"])


class SavedFilterIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    query: str

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, v):
        v = " ".join(str(v or "").split())
        if not v:
            raise ValueError("Enter a name for this filter.")
        if len(v) > 80:
            raise ValueError("Name must be at most 80 characters.")
        return v

    @field_validator("query")
    @classmethod
    def _query(cls, v):
        v = v.lstrip("?")
        if len(v) > 2000:
            raise ValueError("Filter is too long.")
        try:
            f = OverviewFilter(**dict(parse_qsl(v)))   # only valid filters can be saved
        except (ValidationError, TypeError) as e:
            raise ValueError(f"Not a valid filter: {e.errors()[0]['msg'] if isinstance(e, ValidationError) else e}")
        if not f.active:
            raise ValueError("Set at least one filter before saving.")
        return v


def _rows(conn, account_id):
    t = db.saved_filter
    return [{"id": r["id"], "name": r["name"], "query": r["query"], "created_at": r["created_at"].isoformat()}
            for r in conn.execute(select(t).where(t.c.account_id == account_id).order_by(t.c.name)).mappings()]


@router.get("")
def list_filters(acct=Depends(current_account), conn=Depends(get_conn)):
    return _rows(conn, acct["id"])


@router.post("", status_code=201)
def save_filter(body: SavedFilterIn, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    t = db.saved_filter
    if conn.execute(select(t.c.id).where(t.c.account_id == acct["id"], t.c.name == body.name)).first():
        raise HTTPException(409, {"message": f"You already have a filter called “{body.name}”.",
                                  "errors": {"name": "Already used; choose another name."}})
    fid = conn.execute(insert(t).values(account_id=acct["id"], name=body.name, query=body.query).returning(t.c.id)).scalar()
    audit("filter_saved", request, acct, detail={"id": fid, "name": body.name})
    return {"id": fid, "name": body.name, "query": body.query}


@router.delete("/{filter_id}", status_code=204)
def delete_filter(filter_id: int, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    t = db.saved_filter
    n = conn.execute(delete(t).where(t.c.id == filter_id, t.c.account_id == acct["id"])).rowcount
    if not n:
        raise HTTPException(404, "Filter not found.")
    audit("filter_deleted", request, acct, detail={"id": filter_id})
