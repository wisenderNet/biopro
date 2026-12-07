from pydantic import BaseModel, ConfigDict
from typing import Optional
from datetime import datetime

class CompanySettingBase(BaseModel):
    company_name: str = "BioControl - SenseFace 2A"
    tax_id: Optional[str] = None
    address: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    logo_url: Optional[str] = None
    favicon_url: Optional[str] = None
    report_header: Optional[str] = "Departamento de Talento Humano - Control de Asistencia y Nómina"
    report_footer: Optional[str] = "Documento oficial generado por BioControl. Uso confidencial y reservado."
    report_signatures: bool = False
    signature_1_title: Optional[str] = "Elaborado por (RRHH)"
    signature_2_title: Optional[str] = "Revisado por (Jefatura)"
    signature_3_title: Optional[str] = "Aprobado por (Gerencia)"

class CompanySettingUpdate(BaseModel):
    company_name: Optional[str] = None
    tax_id: Optional[str] = None
    address: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    logo_url: Optional[str] = None
    favicon_url: Optional[str] = None
    report_header: Optional[str] = None
    report_footer: Optional[str] = None
    report_signatures: Optional[bool] = None
    signature_1_title: Optional[str] = None
    signature_2_title: Optional[str] = None
    signature_3_title: Optional[str] = None

class CompanySettingOut(CompanySettingBase):
    id: int
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

class CompanySettingPublic(BaseModel):
    company_name: str
    logo_url: Optional[str] = None
    favicon_url: Optional[str] = None
    report_header: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)
