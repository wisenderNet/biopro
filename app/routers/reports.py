from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from datetime import date
from typing import Optional
from app.database import get_db
from app.services.report_generator import ReportGeneratorService
from app.services.auth_service import AuthService

router = APIRouter(prefix="/api/reports", tags=["Reportes"])

@router.get("/preview")
def preview_report(
    type: str = Query("diario", description="diario, mensual_empleado, consolidado_departamento, marcaciones_detalladas, atrasos, salidas_anticipadas, ausencias_faltas, horas_trabajadas, horas_extras, incidencias_pendientes, sincronizacion_dispositivos"),
    start_date: date = Query(...),
    end_date: date = Query(...),
    employee_id: Optional[int] = None,
    department_id: Optional[int] = None,
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_module("reports"))
):
    return ReportGeneratorService.get_report_data(
        db=db,
        report_type=type,
        start_date=start_date,
        end_date=end_date,
        employee_id=employee_id,
        department_id=department_id
    )

@router.get("/export/excel")
def export_excel(
    type: str = Query("diario"),
    start_date: date = Query(...),
    end_date: date = Query(...),
    employee_id: Optional[int] = None,
    department_id: Optional[int] = None,
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_module("reports"))
):
    data = ReportGeneratorService.get_report_data(
        db=db,
        report_type=type,
        start_date=start_date,
        end_date=end_date,
        employee_id=employee_id,
        department_id=department_id
    )
    stream = ReportGeneratorService.export_to_excel(data)
    filename = f"reporte_{type}_{start_date}_{end_date}.xlsx"
    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

@router.get("/export/pdf")
def export_pdf(
    type: str = Query("diario"),
    start_date: date = Query(...),
    end_date: date = Query(...),
    employee_id: Optional[int] = None,
    department_id: Optional[int] = None,
    db: Session = Depends(get_db),
    user=Depends(AuthService.require_module("reports"))
):
    data = ReportGeneratorService.get_report_data(
        db=db,
        report_type=type,
        start_date=start_date,
        end_date=end_date,
        employee_id=employee_id,
        department_id=department_id
    )
    stream = ReportGeneratorService.export_to_pdf(data)
    filename = f"reporte_{type}_{start_date}_{end_date}.pdf"
    return StreamingResponse(
        stream,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename={filename}"}
    )
