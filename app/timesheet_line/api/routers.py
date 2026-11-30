from fastapi import APIRouter, Depends, HTTPException, Query
from typing import List, Dict
from datetime import date
import xmlrpc.client

from sqlmodel import Session

from app.email.api.dependencies import get_common_email_service
from app.email.api.schemas import ApprovedMailRequest, ReviewMailRequest
from app.email.infra.email_service import CommonResendEmailService
from app.email.domain.email_types import TimesheetEmailType
from app.project.domain.gateway import ProjectAssignmentGateway
from app.project.infra.external.odoo_project_assignment_gateway import (
    OdooProjectAssignmentGateway,
)
from app.shared.infra.db.session import get_db
from app.shared.security.dependencies import get_current_user
from app.shared.security.roles import Roles, user_has_role
from app.team.api.dependencies import get_team_access_service
from app.team.application.team_access import TeamAccessService
from app.project.api.schemas import ProjectResponse
from app.timesheet_line.api.schemas import (
    CargarHorasRequest,
    DetailedTimesheetLineResponse,
    EditTimesheetRequest,
    DeleteTimesheetRequest,
    ValidateTimesheetRequest,
)
from app.timesheet_line.application.use_cases.cargar_horas import CargarHorasUseCase
from app.timesheet_line.application.use_cases.delete_timesheet import (
    DeleteTimesheetUseCase,
)
from app.timesheet_line.application.use_cases.edit_timesheet import EditTimesheetUseCase
from app.timesheet_line.application.use_cases.obtener_horas import (
    ListTimesheetLinesUseCase,
)
from app.timesheet_line.application.use_cases.obtener_proyectos_equipo import (
    GetTeamProjectsUseCase,
)
from app.timesheet_line.application.use_cases.validar_timesheet import (
    ValidateTimesheetUseCase,
)
from app.timesheet_line.application.use_cases.review_timesheets import (
    ReviewTimesheetsUseCase,
)
from app.timesheet_line.domain.models import CreateTimesheetLineNotification
from app.timesheet_line.domain.repositories import (
    TimesheetLineGateway,
    TimesheetLineNotificationRepository,
)
from app.shared.infra.external.odoo.odoo_client import (
    get_odoo_connection_dependency,
    OdooConnection,
)
from app.timesheet_line.infra.db.repositories import (
    SQLModelTimesheetLineNotificationRepository,
)
from app.timesheet_line.infra.external.odoo.odoo_timesheet_gateway import (
    OdooTimesheetLineGateway,
)
from app.task.domain.gateway import TaskGateway
from app.task.infra.external.odoo_task_gateway import OdooTaskGateway
from app.users.domain.repositories import EmployeeGateway
from app.users.infra.external.odoo_gateway import OdooEmployeeGateway
from app.timesheet_line.application.excepctions.exceptions import (
    EmployeeNotAssignedToProjectError,
    InvalidHoursError,
    DailyHoursLimitExceededError,
    TimesheetNotFoundError,
    TimesheetNotOwnedError,
    TimesheetCreationError,
    TimesheetDomainError,
    TimesheetListError,
    InvalidDateRangeError,
    InvalidEmployeeIdError,
    EmployeeNotExistsError,
    ProjectNotManagedError,
    TimesheetIdMismatchError,
    TimesheetEditError,
    TimesheetDeleteError,
    TimesheetDeleteForbiddenError,
    OdooValidationError,
    OdooConnectionError,
    TimesheetValidateError,
    ApproverNotFoundError,
    TimesheetReviewError,
    TimesheetReviewForbiddenError,
)


router = APIRouter(prefix="/timesheet", tags=["timesheet"])


def get_timesheet_gateway(
    odoo_connection: OdooConnection = Depends(get_odoo_connection_dependency),
) -> TimesheetLineGateway:
    try:
        return OdooTimesheetLineGateway(odoo_connection)
    except Exception as e:
        raise HTTPException(status_code=500, detail="Error al conectar con el gateway")


def get_employee_gateway(
    odoo_connection: OdooConnection = Depends(get_odoo_connection_dependency),
) -> EmployeeGateway:
    try:
        return OdooEmployeeGateway(odoo_connection)
    except Exception as e:
        raise HTTPException(
            status_code=500, detail="Error al conectar con el gateway de empleados"
        )


def get_task_gateway(
    odoo_connection: OdooConnection = Depends(get_odoo_connection_dependency),
) -> TaskGateway:
    try:
        return OdooTaskGateway(odoo_connection)
    except Exception:
        raise HTTPException(
            status_code=500, detail="Error al conectar con el gateway de tareas"
        )


def get_notification_repository(
    db: Session = Depends(get_db),
) -> TimesheetLineNotificationRepository:
    return SQLModelTimesheetLineNotificationRepository(db)


def get_project_assignment_gateway(
    odoo_connection: OdooConnection = Depends(get_odoo_connection_dependency),
) -> ProjectAssignmentGateway:
    try:
        return OdooProjectAssignmentGateway(odoo_connection)
    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Error al conectar con el gateway de asignaciones a proyecto",
        )


@router.post("/", response_model=list[DetailedTimesheetLineResponse])
async def create_timesheet_line(
    request: list[CargarHorasRequest],
    gateway: TimesheetLineGateway = Depends(get_timesheet_gateway),
    project_assignment_gateway: ProjectAssignmentGateway = Depends(
        get_project_assignment_gateway
    ),
    employee_gateway: EmployeeGateway = Depends(get_employee_gateway),
    current_user: dict = Depends(get_current_user),
):
    """
    Crea nuevas líneas de timesheet.

    Sólo se cargan horas a nombre propio: el ``employee_id`` de cada línea debe
    ser el del usuario autenticado; si no, 403. Además exige que el empleado
    esté asignado al proyecto (``project.assignment`` vigente en la fecha) o lo
    gerencie / sea su Project Manager; si no, 403.

    Args:
        request: Lista de datos de las líneas de timesheet a crear
        gateway: Gateway de timesheet (inyectado)

    Returns:
        list[DetailedTimesheetLineResponse]: Lista de líneas de timesheet creadas con detalles
    """
    if any(line.employee_id != current_user["user_id"] for line in request):
        raise HTTPException(
            status_code=403,
            detail="Solo podés cargar horas a tu propio nombre.",
        )
    try:
        use_case = CargarHorasUseCase(
            gateway, project_assignment_gateway, employee_gateway
        )
        lines = use_case.execute(request)
        return lines
    except InvalidHoursError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except DailyHoursLimitExceededError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except EmployeeNotAssignedToProjectError as e:
        raise HTTPException(status_code=403, detail=e.message)
    except xmlrpc.client.Fault as fault_error:
        # Error específico de Odoo (validaciones, restricciones, etc.)
        raise HTTPException(
            status_code=422,
            detail=f"Error de validación de Odoo: {fault_error.faultString}",
        )
    except xmlrpc.client.ProtocolError as protocol_error:
        # Error de protocolo HTTP/HTTPS
        raise HTTPException(
            status_code=503,
            detail=f"Error de conexión con Odoo: {protocol_error.errcode} - {protocol_error.errmsg}",
        )
    except OdooValidationError as e:
        # Devolver exactamente el error que retorna Odoo
        raise HTTPException(
            status_code=422,
            detail=f"Error de validación de Odoo: {e.odoo_error_message}",
        )
    except OdooConnectionError as e:
        raise HTTPException(status_code=503, detail=e.message)
    except TimesheetNotFoundError as e:
        raise HTTPException(status_code=404, detail=e.message)
    except TimesheetCreationError as e:
        raise HTTPException(status_code=422, detail=e.message)
    except TimesheetDomainError as e:
        # Captura cualquier otra excepción del dominio
        raise HTTPException(status_code=400, detail=e.message)


@router.get("/", response_model=List[DetailedTimesheetLineResponse])
def list_timesheet_lines(
    gateway: OdooTimesheetLineGateway = Depends(get_timesheet_gateway),
    employee_gateway: EmployeeGateway = Depends(get_employee_gateway),
    employee_id: int | None = Query(None, description="ID del empleado para filtrar"),
    date_from: date | None = Query(
        None, description="Fecha de inicio del rango (YYYY-MM-DD)"
    ),
    date_to: date | None = Query(
        None, description="Fecha de fin del rango (YYYY-MM-DD)"
    ),
    project_id: int | None = Query(None, description="ID del proyecto para filtrar"),
    validated: bool | None = Query(
        None, description="Filtrar por estado de validación"
    ),
    current_user: dict = Depends(get_current_user),
    notification_repository: TimesheetLineNotificationRepository = Depends(
        get_notification_repository
    ),
    task_gateway: TaskGateway = Depends(get_task_gateway),
    team: bool | None = Query(None, description="Filtrar por equipo"),
    team_access: TeamAccessService = Depends(get_team_access_service),
):
    """
    Lista todas las líneas de timesheet con filtros obligatorios.

    Args:
        gateway: Gateway de timesheet (inyectado)
        employee_gateway: Gateway de empleados (inyectado)
        employee_id: ID del empleado para filtrar (obligatorio)
        date_from: Fecha de inicio del rango para filtrar (obligatorio)
        date_to: Fecha de fin del rango para filtrar (obligatorio)
        project_id: ID del proyecto para filtrar (opcional)
        validated: Filtrar por estado de validación (opcional)

    Returns:
        List[DetailedTimesheetLineResponse]: Lista de líneas de timesheet
    """
    current_employee_id: int = current_user["user_id"]

    # Ver más allá de las propias horas requiere un respaldo real en Odoo: la
    # vista plana de equipo ("Horas del equipo") es sólo para gerentes de
    # proyectos (deliveries); el rol approver no habilita ver a toda la empresa
    # ni reemplaza ese respaldo.
    #
    # Excepción: en la vista de UN proyecto (team + project_id) el acceso lo decide
    # el caso de uso (`can_access_project`: gerenciarlo o cubrirlo). Resolver antes
    # el equipo completo del usuario cuesta varias consultas a Odoo y no agrega
    # ninguna garantía.
    project_scoped = bool(team) and project_id is not None and employee_id is None
    can_view_team = False
    if team and not project_scoped:
        can_view_team = team_access.can_view_team_hours(current_employee_id)

    requires_elevated = (
        employee_id is not None and current_employee_id != employee_id
    ) or (employee_id is None)

    if requires_elevated and not can_view_team and not project_scoped:
        raise HTTPException(
            status_code=403, detail="No tienes permisos para ver esta información"
        )

    try:
        id = current_employee_id
        use_case = ListTimesheetLinesUseCase(
            gateway,
            employee_gateway,
            notification_repository,
            task_gateway,
            team_access,
        )
        timesheets = use_case.execute(
            employee_id,
            date_from,
            date_to,
            project_id,
            validated,
            team,
            id,
        )
        return timesheets
    except InvalidEmployeeIdError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except EmployeeNotExistsError as e:
        raise HTTPException(status_code=404, detail=e.message)
    except InvalidDateRangeError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except ProjectNotManagedError as e:
        raise HTTPException(status_code=403, detail=e.message)
    except TimesheetListError as e:
        raise HTTPException(status_code=422, detail=e.message)
    except TimesheetDomainError as e:
        # Captura cualquier otra excepción del dominio
        raise HTTPException(status_code=400, detail=e.message)


@router.get("/team-projects", response_model=List[ProjectResponse])
async def list_team_projects(
    date_from: date | None = Query(
        None, description="Fecha de inicio del rango (YYYY-MM-DD)"
    ),
    date_to: date | None = Query(
        None, description="Fecha de fin del rango (YYYY-MM-DD)"
    ),
    gateway: OdooTimesheetLineGateway = Depends(get_timesheet_gateway),
    current_user: dict = Depends(get_current_user),
    team_access: TeamAccessService = Depends(get_team_access_service),
):
    """
    Proyectos con horas de empleados que el usuario logueado puede validar
    (mismo criterio que `POST /timesheet/validate`), para el filtro de
    proyecto en la pantalla de validación de horas.
    """
    current_employee_id: int = current_user["user_id"]
    use_case = GetTeamProjectsUseCase(team_access, gateway)
    projects = use_case.execute(current_employee_id, date_from, date_to)
    return [ProjectResponse(id=p.id, name=p.name) for p in projects]


@router.delete("/", response_model=Dict[str, str])
async def delete_timesheet_line(
    request: DeleteTimesheetRequest,
    gateway: TimesheetLineGateway = Depends(get_timesheet_gateway),
    current_user: dict = Depends(get_current_user),
    team_access: TeamAccessService = Depends(get_team_access_service),
):
    """
    Elimina múltiples líneas de timesheet.

    Permitido sobre las propias horas no validadas, o sobre las que el
    usuario puede validar (es gerente del proyecto de la línea).

    Args:
        request: Objeto con lista de IDs de las líneas de timesheet a eliminar
        gateway: Gateway de timesheet (inyectado)

    Returns:
        Dict[str, str]: Mensaje de éxito
    """
    try:
        use_case = DeleteTimesheetUseCase(gateway, team_access)
        success = use_case.execute(
            request.ids, requester_employee_id=current_user["user_id"]
        )
        return {"message": "Líneas de timesheet eliminadas correctamente"}
    except TimesheetNotFoundError as e:
        raise HTTPException(status_code=404, detail=e.message)
    except TimesheetDeleteForbiddenError as e:
        raise HTTPException(status_code=403, detail=e.message)
    except TimesheetDeleteError as e:
        raise HTTPException(status_code=422, detail=e.message)
    except TimesheetDomainError as e:
        # Captura cualquier otra excepción del dominio
        raise HTTPException(status_code=400, detail=e.message)


@router.put("/{timesheet_id}")
def edit_timesheet(
    timesheet_id: int,
    req: EditTimesheetRequest,
    gateway: TimesheetLineGateway = Depends(get_timesheet_gateway),
    current_user: dict = Depends(get_current_user),
) -> Dict[str, bool]:
    """Edita una línea de hoja de tiempo existente.

    Args:
        timesheet_id: ID de la línea de hoja de tiempo a editar
        req: Datos de la línea de hoja de tiempo
        gateway: Gateway para interactuar con Odoo

    Returns:
        Dict[str, bool]: Resultado de la operación

    Raises:
        HTTPException: Si hay un error al editar la línea
    """
    roles: list[int] = current_user["roles"]
    is_admin = user_has_role(roles, Roles.approver)

    if req.validated and not is_admin:
        raise HTTPException(
            status_code=403,
            detail="No tienes permisos para editar las líneas de timesheet si ya fueron validadas",
        )

    try:
        # Asegurar que el ID en la URL coincide con el ID en el body
        if timesheet_id != req.id:
            raise TimesheetIdMismatchError(timesheet_id, req.id)

        use_case = EditTimesheetUseCase(gateway, current_user["user_id"])
        success = use_case.execute(req)
        return {"success": success}
    except TimesheetIdMismatchError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except InvalidHoursError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except TimesheetNotFoundError as e:
        raise HTTPException(status_code=404, detail=e.message)
    except TimesheetNotOwnedError as e:
        raise HTTPException(status_code=403, detail=e.message)
    except TimesheetEditError as e:
        raise HTTPException(status_code=422, detail=e.message)
    except TimesheetDomainError as e:
        # Captura cualquier otra excepción del dominio
        raise HTTPException(status_code=400, detail=e.message)

@router.post("/validate", response_model=Dict[str, bool])
async def validate_timesheet_lines(
    request: ApprovedMailRequest,
    gateway: TimesheetLineGateway = Depends(get_timesheet_gateway),
    email_service: CommonResendEmailService = Depends(get_common_email_service),
    employee_gateway: EmployeeGateway = Depends(get_employee_gateway),
    notification_repository: TimesheetLineNotificationRepository = Depends(
        get_notification_repository
    ),
    team_access: TeamAccessService = Depends(get_team_access_service),
    current_user: dict = Depends(get_current_user),
):
    """
    Valida múltiples líneas de timesheet (marca validated=True).
    Permitido para: líderes de Odoo (jerarquía o proyectos gerenciados) y
    miembros con permiso 'validate' en el equipo de su líder.
    """
    validator_employee_id: int = current_user["user_id"]

    # La autoridad se decide por línea (PM/gerente del proyecto de cada una) en
    # el caso de uso; no hace falta resolver antes el equipo del validador.
    try:
        use_case = ValidateTimesheetUseCase(
            gateway, email_service, employee_gateway, notification_repository, team_access
        )
        success = await use_case.execute(
            request.timesheetline_ids,
            request.approver_mail,
            validator_employee_id=validator_employee_id,
        )
        return {"success": success}
    except TimesheetNotFoundError as e:
        raise HTTPException(status_code=404, detail=e.message)
    except TimesheetValidateError as e:
        raise HTTPException(status_code=422, detail=e.message)
    except TimesheetDomainError as e:
        # Captura cualquier otra excepción del dominio
        raise HTTPException(status_code=400, detail=e.message)


@router.post("/review", response_model=Dict[str, bool])
async def review_mail(
    request: ReviewMailRequest,
    email_service: CommonResendEmailService = Depends(get_common_email_service),
    employee_gateway: EmployeeGateway = Depends(get_employee_gateway),
    timesheet_gateway: TimesheetLineGateway = Depends(get_timesheet_gateway),
    current_user: dict = Depends(get_current_user),
    notification_repository: TimesheetLineNotificationRepository = Depends(
        get_notification_repository
    ),
    team_access: TeamAccessService = Depends(get_team_access_service),
):
    """
    Envía correos de revisión o eliminación a los empleados sobre sus timesheets.

    Requiere el rol approver Y autoridad sobre cada línea (gerente o PM de su
    proyecto): rechazar horas de proyectos ajenos devuelve 403.

    Args:
        request: Objeto con lista de IDs de timesheets, email del aprobador, mensaje opcional y tipo de email
        email_service: Servicio de email (inyectado)
        employee_gateway: Gateway de empleados (inyectado)
        timesheet_gateway: Gateway de timesheet (inyectado)
        notification_repository: Repositorio de notificaciones (inyectado)

    Returns:
        Dict[str, bool]: Resultado del envío
    """
    roles: list[int] = current_user["roles"]
    is_admin = user_has_role(roles, Roles.approver)
    if not is_admin:
        raise HTTPException(
            status_code=403,
            detail="No tienes permisos para enviar correos de revisión",
        )

    try:
        use_case = ReviewTimesheetsUseCase(
            employee_gateway,
            timesheet_gateway,
            email_service,
            notification_repository,
            team_access,
        )
        # Obtener el tipo de email del request (por defecto REVIEW)
        email_type = request.email_type or TimesheetEmailType.REVIEW
        success = await use_case.execute(
            request.timesheetline_ids,
            request.approver_mail,
            request.body,
            email_type,
            reviewer_employee_id=current_user["user_id"],
        )
        return {"success": success}
    except ApproverNotFoundError as e:
        raise HTTPException(status_code=404, detail=e.message)
    except TimesheetNotFoundError as e:
        raise HTTPException(status_code=404, detail=e.message)
    except TimesheetReviewForbiddenError as e:
        raise HTTPException(status_code=403, detail=e.message)
    except TimesheetReviewError as e:
        raise HTTPException(status_code=500, detail=e.message)
    except TimesheetDomainError as e:
        # Captura cualquier otra excepción del dominio
        raise HTTPException(status_code=400, detail=e.message)
