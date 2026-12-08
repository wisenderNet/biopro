"""
Revisión de bajas y PIN reutilizados (v1.0.6).

Hasta la v1.0.5, desactivar un empleado lo borraba del biométrico. El equipo veía su PIN libre y se
lo ofrecía a la siguiente persona que se registraba, de modo que las marcaciones de la persona nueva
llegaban con el PIN del empleado dado de baja (y BioAccess hasta lo volvía a activar).

Este servicio encuentra esos casos para que el usuario decida:
  - retained: empleados de baja con marcaciones posteriores a su baja (posible PIN reutilizado).
  - reactivated: empleados que se dieron de baja y aparecen activos sin que nadie los reactivara
    (los reactivó la sincronización con BioAccess).
  - pending_block: empleados de baja que todavía no tienen la baja segura en el equipo (su PIN está
    libre en el biométrico y puede reasignarse).
"""
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional

from sqlalchemy import func, or_, and_
from sqlalchemy.orm import Session

from app.models.attendance_raw import AttendanceRaw
from app.models.audit import AuditLog
from app.models.employee import Employee

AUDIT_UTC_OFFSET = timedelta(hours=5)  # auditoría en UTC; marcaciones en hora local de Ecuador


def _owned_punches(employee: Employee):
    return or_(AttendanceRaw.employee_id == employee.id,
               and_(AttendanceRaw.employee_id.is_(None), AttendanceRaw.user_pin == employee.biometric_pin))


def _emp_dict(e: Employee) -> Dict[str, Any]:
    return {
        "id": e.id, "biometric_pin": e.biometric_pin, "employee_code": e.employee_code,
        "full_name": e.full_name, "department": e.department.name if e.department else None,
        "is_active": e.is_active, "deactivated_at": e.deactivated_at.isoformat() if e.deactivated_at else None,
        "device_blocked": bool(e.device_blocked),
    }


def _punch_summary(db: Session, employee: Employee, since: datetime) -> Dict[str, Any]:
    q = db.query(func.count(AttendanceRaw.id), func.min(AttendanceRaw.timestamp), func.max(AttendanceRaw.timestamp)) \
        .filter(_owned_punches(employee), AttendanceRaw.timestamp > since)
    count, first, last = q.one()
    return {"count": int(count or 0), "first": first.isoformat() if first else None,
            "last": last.isoformat() if last else None}


def last_status_actions(db: Session) -> Dict[int, tuple]:
    """Última acción de alta/baja/edición hecha por un usuario, por empleado: {id: (acción, fecha UTC)}."""
    out: Dict[int, tuple] = {}
    rows = db.query(AuditLog.entity_id, AuditLog.action, AuditLog.created_at).filter(
        AuditLog.entity == "employee", AuditLog.action.in_(("DEACTIVATE", "ACTIVATE", "UPDATE", "CREATE", "TRANSFER_PIN"))
    ).order_by(AuditLog.created_at.asc(), AuditLog.id.asc()).all()
    for entity_id, action, created in rows:
        try:
            out[int(entity_id)] = (action, created)
        except (TypeError, ValueError):
            continue
    return out


ARCHIVED_PIN_RE = r"^\d+-B\d+$"


def is_archived_pin(pin: Optional[str]) -> bool:
    import re
    return bool(re.match(ARCHIVED_PIN_RE, str(pin or "")))


def deactivation_starts(db: Session) -> Dict[int, datetime]:
    """Inicio (hora local) de la baja vigente según auditoría: la primera baja después del último
    alta/edición hecha por un usuario. Si hubo varias bajas seguidas (porque el biométrico lo reactivaba),
    cuenta la primera, que es cuando el equipo liberó el PIN."""
    starts: Dict[int, Optional[datetime]] = {}
    rows = db.query(AuditLog.entity_id, AuditLog.action, AuditLog.created_at).filter(
        AuditLog.entity == "employee", AuditLog.action.in_(("DEACTIVATE", "ACTIVATE", "UPDATE", "CREATE", "TRANSFER_PIN"))
    ).order_by(AuditLog.created_at.asc(), AuditLog.id.asc()).all()
    for entity_id, action, created in rows:
        try:
            eid = int(entity_id)
        except (TypeError, ValueError):
            continue
        if action == "DEACTIVATE":
            if starts.get(eid) is None:
                starts[eid] = created - AUDIT_UTC_OFFSET
        else:
            starts[eid] = None
    return {k: v.replace(microsecond=0) for k, v in starts.items() if v is not None}


def build_review(db: Session) -> Dict[str, Any]:
    employees: List[Employee] = [e for e in db.query(Employee).all() if not is_archived_pin(e.biometric_pin)]
    actions = last_status_actions(db)
    starts = deactivation_starts(db)
    retained, reactivated, pending_block = [], [], []

    for e in employees:
        if not e.is_active:
            if e.deactivated_at:
                summary = _punch_summary(db, e, e.deactivated_at)
                if summary["count"]:
                    since = min(filter(None, [e.deactivated_at, starts.get(e.id)]))
                    retained.append({**_emp_dict(e), "punches": summary,
                                     "suggested_since": since.replace(microsecond=0).isoformat()})
                    continue
            if not e.device_blocked:
                pending_block.append(_emp_dict(e))
        else:
            last = actions.get(e.id)
            if last and last[0] == "DEACTIVATE":
                since = last[1] - AUDIT_UTC_OFFSET
                first = starts.get(e.id) or since
                reactivated.append({**_emp_dict(e), "deactivated_on": since.isoformat(),
                                    "suggested_since": first.isoformat(),
                                    "punches": _punch_summary(db, e, min(first, since))})

    retained.sort(key=lambda x: x["punches"]["last"] or "", reverse=True)
    reactivated.sort(key=lambda x: x["deactivated_on"], reverse=True)
    pending_block.sort(key=lambda x: int(x["biometric_pin"]) if str(x["biometric_pin"]).isdigit() else 0)
    return {
        "retained": retained,
        "reactivated": reactivated,
        "pending_block": pending_block,
        "total_alerts": len(retained) + len(reactivated),
    }


def count_alerts(db: Session) -> int:
    try:
        return build_review(db)["total_alerts"]
    except Exception:
        return 0


def punches_after(db: Session, employee: Employee, since: Optional[datetime]) -> List[AttendanceRaw]:
    q = db.query(AttendanceRaw).filter(_owned_punches(employee))
    if since:
        q = q.filter(AttendanceRaw.timestamp > since)
    return q.order_by(AttendanceRaw.timestamp.asc()).all()
