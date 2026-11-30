# Es un ejemplo, podría tener otro nombre etc

from datetime import date
from typing import List, Optional
from app.project.domain.gateway import ProjectAssignmentGateway
from app.timesheet_line.api.schemas import CargarHorasRequest
from app.timesheet_line.domain.models import DetailedTimesheetLine, TimesheetLine
from app.timesheet_line.domain.repositories import TimesheetLineGateway
from app.timesheet_line.application.excepctions.exceptions import (
    EmployeeNotAssignedToProjectError,
    DailyHoursLimitExceededError,
    InvalidHoursError,
    TimesheetCreationError,
    TimesheetNotFoundError,
)
from app.timesheet_line.domain.limits import MAX_HOURS_PER_DAY
from app.users.domain.repositories import EmployeeGateway


class CargarHorasUseCase:
    def __init__(
        self,
        timesheet_line_gateway: TimesheetLineGateway,
        project_assignment_gateway: ProjectAssignmentGateway,
        employee_gateway: Optional[EmployeeGateway] = None,
    ):
        self.timesheet_line_gateway = timesheet_line_gateway
        self.project_assignment_gateway = project_assignment_gateway
        self.employee_gateway = employee_gateway

    def _can_load_hours(self, req: CargarHorasRequest) -> bool:
        """Asignación vigente al proyecto en la fecha de la línea, o ser el
        gerente o el Project Manager del proyecto (mismo criterio que
        ``GET /projects/``)."""
        if self.project_assignment_gateway.is_employee_assigned(
            req.employee_id, req.project_id, req.date
        ):
            return True
        if self.employee_gateway is None:
            return False
        user_id = self.employee_gateway.get_user_id_by_employee_id(req.employee_id)
        if user_id is None:
            return False
        approvers = self.project_assignment_gateway.get_project_approvers(
            [req.project_id]
        )
        return any(uid == user_id for uid, _ in approvers.get(req.project_id, []))

    def validate_assignment(self, req: CargarHorasRequest) -> None:
        """Lanza ``EmployeeNotAssignedToProjectError`` si la persona no está
        asignada al proyecto en la fecha de la línea ni lo gerencia / es su PM."""
        if self._can_load_hours(req):
            return
        # Sólo en el camino de error: datos para explicar el motivo.
        raise EmployeeNotAssignedToProjectError(
            req.employee_id,
            req.project_id,
            project_name=self.project_assignment_gateway.get_project_name(
                req.project_id
            ),
            assigned_from=(
                self.project_assignment_gateway.get_assignment_start_date(
                    req.employee_id, req.project_id
                )
            ),
            requested_date=req.date,
        )

    def validate_daily_limit(self, requests: list[CargarHorasRequest]) -> None:
        """Ninguna persona puede superar MAX_HOURS_PER_DAY en un día, contando lo
        ya cargado más todo el lote que se está creando."""
        requested: dict[tuple[int, date], float] = {}
        for req in requests:
            key = (req.employee_id, req.date)
            requested[key] = requested.get(key, 0.0) + req.hours

        for (employee_id, day), new_hours in requested.items():
            existing = sum(
                line.hours
                for line in self.timesheet_line_gateway.all(
                    employee_id=employee_id, date_from=day, date_to=day
                )
            )
            if existing + new_hours > MAX_HOURS_PER_DAY:
                raise DailyHoursLimitExceededError(
                    day, existing, new_hours, MAX_HOURS_PER_DAY
                )

    def execute(
        self, requests: list[CargarHorasRequest]
    ) -> list[DetailedTimesheetLine]:
        """
        Ejecuta la creación de líneas de timesheet.

        Sólo se puede cargar horas a proyectos a los que el empleado está
        asignado (``project.assignment`` vigente en la fecha de la línea) o
        que gerencia o es su Project Manager. Se valida todo el lote antes de crear nada.

        Args:
            requests: Lista de peticiones para crear líneas de timesheet

        Returns:
            list[DetailedTimesheetLine]: Lista de líneas de timesheet creadas

        Raises:
            InvalidHoursError: Cuando las horas son negativas
            DailyHoursLimitExceededError: Si se supera el máximo de horas por día
            EmployeeNotAssignedToProjectError: Sin asignación ni gerencia del proyecto
            TimesheetCreationError: Para errores de creación
            TimesheetNotFoundError: Cuando no se pueden obtener las líneas creadas
        """
        timesheet_lines = []
        for req in requests:
            if req.hours < 0:
                raise InvalidHoursError(req.hours)

            self.validate_assignment(req)

            timesheet_line = TimesheetLine.from_request(
                id=None,
                name=req.name,
                employee_id=req.employee_id,
                project_id=req.project_id,
                hours=req.hours,
                date=req.date,
                task_id=req.task_id,
            )
            timesheet_lines.append(timesheet_line)

        self.validate_daily_limit(requests)

        # Crear todas las líneas en batch
        line_ids = self.timesheet_line_gateway.create(timesheet_lines)
        if not line_ids:
            raise TimesheetCreationError()

        # Obtener todas las líneas creadas
        new_timesheet_lines = self.timesheet_line_gateway.get_by_ids(line_ids)
        if not new_timesheet_lines:
            raise TimesheetCreationError(
                "No se pudieron obtener las líneas de timesheet creadas"
            )

        return new_timesheet_lines
