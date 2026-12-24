"""Care team contacts and clinician feedback for one patient. Access: the patient's group, as everywhere.

The audit log records who did what to which note or contact, never the note text itself."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import feedback as fb
from ..auth import audit, current_account, get_conn
from .medical import _allowed

router = APIRouter(prefix="/api/patients", tags=["feedback"])


def _member_ok(conn, pid, mid):
    if mid is not None and not fb.get_member(conn, pid, mid):
        raise HTTPException(400, {"message": "That care-team member is not on this patient's team.",
                                  "errors": {"member_id": "Choose someone on this patient's care team."}})


@router.get("/{patient_id}/feedback")
def get_feedback(patient_id: UUID, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    p = _allowed(conn, acct, patient_id, request)
    audit("view_patient_feedback", request, acct, patient_id=patient_id, group_id=p["group_id"])
    return fb.view(conn, patient_id, acct["id"])


@router.post("/{patient_id}/feedback", status_code=201)
def post_feedback(patient_id: UUID, body: fb.FeedbackIn, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    p = _allowed(conn, acct, patient_id, request)
    _member_ok(conn, patient_id, body.member_id)
    nid = fb.add_note(conn, patient_id, body, acct["id"])
    audit("feedback_added", request, acct, patient_id=patient_id, group_id=p["group_id"],
          detail={"note_id": nid, "chars": len(body.body), "member_id": body.member_id})
    return fb.view(conn, patient_id, acct["id"])


def _own_note(conn, acct, pid, nid):
    note = fb.get_note(conn, pid, nid)
    if not note or note["deleted_at"] is not None:
        raise HTTPException(404, "Note not found.")
    if note["author_id"] != acct["id"]:
        raise HTTPException(403, "Only the author can change this note.")
    if not fb.can_change(note, acct["id"]):
        raise HTTPException(409, f"Notes can be changed for {fb.EDIT_WINDOW.total_seconds() / 3600:.0f} hours after writing. "
                                 "Add a new note instead.")
    return note


@router.put("/{patient_id}/feedback/{note_id}")
def put_feedback(patient_id: UUID, note_id: int, body: fb.FeedbackIn, request: Request,
                 acct=Depends(current_account), conn=Depends(get_conn)):
    p = _allowed(conn, acct, patient_id, request)
    note = _own_note(conn, acct, patient_id, note_id)
    if body.member_id != note["member_id"]:
        _member_ok(conn, patient_id, body.member_id)
    if fb.edit_note(conn, note, body, acct["id"]):
        audit("feedback_edited", request, acct, patient_id=patient_id, group_id=p["group_id"],
              detail={"note_id": note_id, "chars": len(body.body)})
    return fb.view(conn, patient_id, acct["id"])


@router.delete("/{patient_id}/feedback/{note_id}")
def delete_feedback(patient_id: UUID, note_id: int, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    p = _allowed(conn, acct, patient_id, request)
    note = _own_note(conn, acct, patient_id, note_id)
    fb.delete_note(conn, note, acct["id"])
    audit("feedback_deleted", request, acct, patient_id=patient_id, group_id=p["group_id"], detail={"note_id": note_id})
    return fb.view(conn, patient_id, acct["id"])


@router.post("/{patient_id}/care-team", status_code=201)
def post_member(patient_id: UUID, body: fb.MemberIn, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    p = _allowed(conn, acct, patient_id, request)
    m = fb.add_member(conn, patient_id, body, acct["id"])
    audit("care_team_added", request, acct, patient_id=patient_id, group_id=p["group_id"],
          detail={"member_id": m["id"], "profession": fb.profession_label(m)})
    return fb.view(conn, patient_id, acct["id"])


@router.put("/{patient_id}/care-team/{member_id}")
def put_member(patient_id: UUID, member_id: int, body: fb.MemberIn, request: Request,
               acct=Depends(current_account), conn=Depends(get_conn)):
    p = _allowed(conn, acct, patient_id, request)
    if not fb.update_member(conn, patient_id, member_id, body):
        raise HTTPException(404, "Care-team member not found.")
    audit("care_team_updated", request, acct, patient_id=patient_id, group_id=p["group_id"], detail={"member_id": member_id})
    return fb.view(conn, patient_id, acct["id"])


@router.delete("/{patient_id}/care-team/{member_id}")
def delete_member(patient_id: UUID, member_id: int, request: Request, acct=Depends(current_account), conn=Depends(get_conn)):
    p = _allowed(conn, acct, patient_id, request)
    if not fb.remove_member(conn, patient_id, member_id, acct["id"]):
        raise HTTPException(404, "Care-team member not found.")
    audit("care_team_removed", request, acct, patient_id=patient_id, group_id=p["group_id"], detail={"member_id": member_id})
    return fb.view(conn, patient_id, acct["id"])
