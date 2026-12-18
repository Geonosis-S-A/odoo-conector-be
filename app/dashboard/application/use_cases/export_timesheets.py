"""Caso de uso para exportar timesheets como excel."""

import unicodedata
from datetime import date
from typing import Dict, List, Optional
from app.auth.application.use_cases.exceptions.exceptions import UserNotFound
from app.project.domain.gateway import ProjectAssignmentGateway
from app.timesheet_line.domain.repositories import TimesheetLineGateway
from app.users.domain.repositories import EmployeeGateway
from app.task.domain.gateway import TaskGateway
from app.task.domain.models import TaskWithParentInfo
from app.employee_price.domain.repositories import EmployeePriceRepository
from app.dashboard.application.price_utils import build_price_index, get_cost_for_date
import pandas as pd


PERSONAL_TIME_TASK_NAME = "gestion interna"


def _normalize(name: str) -> str:
    """Minúsculas, sin tildes ni espacios sobrantes."""
    decomposed = unicodedata.normalize("NFKD", name or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).strip().lower()


class ExportTimesheetsByTeamUseCase:
    """Caso de uso para exportar timesheets como excel por equipo."""

    def __init__(
        self,
        timesheet_line_gateway: TimesheetLineGateway,
        employee_gateway: EmployeeGateway,
        task_gateway: TaskGateway,
        manager_employee_id: int,
        project_assignment_gateway: ProjectAssignmentGateway,
        employee_price_repository: Optional[EmployeePriceRepository] = None,
        dolar_value: float = 0,
    ):
        self.timesheet_line_gateway = timesheet_line_gateway
        self.employee_gateway = employee_gateway
        self.task_gateway = task_gateway
        self.manager_employee_id = manager_employee_id
        self.project_assignment_gateway = project_assignment_gateway
        self.employee_price_repository = employee_price_repository
        self.dolar_value = dolar_value

    def _build_task_hierarchy(
        self, task_info: TaskWithParentInfo, tasks_info: Dict[int, TaskWithParentInfo]
    ) -> List[str]:
        """Construye la jerarquía completa de una tarea desde la raíz hasta la tarea actual."""
        current_task = task_info

        # Construir la cadena de jerarquía de abajo hacia arriba
        chain = []
        while current_task:
            chain.append(current_task.name)
            if current_task.parent_id and current_task.parent_id in tasks_info:
                current_task = tasks_info[current_task.parent_id]
            else:
                current_task = None

        # Invertir para obtener de arriba hacia abajo (padre -> hijo -> nieto)
        return list(reversed(chain))

    def _leave_type(
        self, task_id_field, tasks_info: Dict[int, TaskWithParentInfo]
    ) -> str:
        """Tipo de licencia de una línea.

        Si la tarea cuelga de "Gestión interna", devuelve la subtarea (enfermedad,
        estudio, etc.); si se cargó directo en "Gestión interna", devuelve
        "Gestión interna". Si no es gestión interna, devuelve "".
        """
        if not isinstance(task_id_field, list) or not task_id_field:
            return ""
        task_info = tasks_info.get(task_id_field[0])
        if task_info:
            hierarchy = self._build_task_hierarchy(task_info, tasks_info)
        else:
            hierarchy = [task_id_field[1]] if len(task_id_field) > 1 else []
        for idx, name in enumerate(hierarchy):
            if _normalize(name) == PERSONAL_TIME_TASK_NAME:
                if idx + 1 < len(hierarchy):
                    return hierarchy[idx + 1]
                return name
        return ""

    def _get_max_hierarchy_depth(
        self, tasks_info: Dict[int, TaskWithParentInfo]
    ) -> int:
        """Calcula la profundidad máxima de jerarquía en todas las tareas."""
        max_depth = 0
        for task_info in tasks_info.values():
            hierarchy = self._build_task_hierarchy(task_info, tasks_info)
            max_depth = max(max_depth, len(hierarchy))
        return max_depth

    def _fetch_team_lines(self, date_from: date, date_to: date) -> List[dict]:
        """Trae las líneas de horas que le corresponden al solicitante."""
        manager_user_id = self.employee_gateway.get_user_id_by_employee_id(
            self.manager_employee_id
        )
        if not manager_user_id:
            raise UserNotFound("Manager not found")
        # Misma regla que el resumen del dashboard: equipo = jerarquía de Odoo;
        # las horas de los proyectos que gerencia o de los que es PM se suman
        # en la consulta. Un PM puro no suma su jerarquía.
        if self.project_assignment_gateway.is_project_manager_only(manager_user_id):
            team_employee_ids = []
        else:
            users = self.timesheet_line_gateway.get_team_users(
                manager_user_id, self.manager_employee_id
            )
            team_employee_ids = [user["id"] for user in users]

        # Obtengo los timesheets de los ids que paso y que pertenecen al equipo del manager
        return self.timesheet_line_gateway.all_by_employees_with_requester_user_id(
            team_employee_ids, date_from, date_to, manager_user_id
        )

    def list_projects(self, date_from: date, date_to: date) -> List[dict]:
        """Proyectos con horas en el rango (los que podrían ir en el Excel).

        Devuelve ``{id, name, active, stage}`` ordenados por nombre; ``active``
        es False para los proyectos archivados en Odoo y ``stage`` es el nombre
        de su etapa (To Do, In Progress, Done, Cancelled...).
        """
        names: Dict[int, str] = {}
        for line in self._fetch_team_lines(date_from, date_to):
            project = line.get("project_id")
            if isinstance(project, list) and len(project) > 1:
                names[project[0]] = project[1]
        if not names:
            return []
        status_by_id = self.timesheet_line_gateway.get_projects_status(
            list(names.keys())
        )
        projects = [
            {
                "id": pid,
                "name": name,
                "active": status_by_id.get(pid, {}).get("active", True),
                "stage": status_by_id.get(pid, {}).get("stage"),
            }
            for pid, name in names.items()
        ]
        return sorted(projects, key=lambda p: p["name"].lower())

    def execute(
        self,
        date_from: date,
        date_to: date,
        project_ids: Optional[List[int]] = None,
    ):
        timesheet_lines = self._fetch_team_lines(date_from, date_to)

        # Filtro opcional por proyectos; sin él se exporta todo (como siempre).
        if project_ids is not None:
            selected = set(project_ids)
            timesheet_lines = [
                line
                for line in timesheet_lines
                if isinstance(line.get("project_id"), list)
                and line["project_id"][0] in selected
            ]

        # Obtener precios de empleados si el repositorio está disponible
        price_index = {}
        if self.employee_price_repository:
            # Extraer employee_ids únicos de los timesheets
            unique_employee_ids = set()
            for line in timesheet_lines:
                if "employee_id" in line and isinstance(line["employee_id"], list):
                    unique_employee_ids.add(line["employee_id"][0])

            # Obtener precios para estos empleados
            if unique_employee_ids:
                employee_prices = self.employee_price_repository.get_by_user_ids(
                    list(unique_employee_ids)
                )
                price_index = build_price_index(employee_prices)

        # Extraer todos los task_ids únicos de los timesheets
        task_ids = set()
        for line in timesheet_lines:
            if (
                line.get("task_id")
                and isinstance(line["task_id"], list)
                and len(line["task_id"]) > 0
            ):
                task_ids.add(line["task_id"][0])

        # Obtener información completa de las tareas incluyendo jerarquías
        tasks_info = {}
        if task_ids:
            tasks_info = self.task_gateway.get_tasks_info_with_parents(list(task_ids))

            # Obtener todas las tareas padre que necesitamos para construir jerarquías completas
            all_parent_ids = set()
            for task_info in tasks_info.values():
                current_task = task_info
                while current_task and current_task.parent_id:
                    all_parent_ids.add(current_task.parent_id)
                    # Para evitar bucles infinitos, solo seguimos si no tenemos ya la info del padre
                    if current_task.parent_id not in tasks_info:
                        break
                    current_task = tasks_info.get(current_task.parent_id)

            # Obtener información de tareas padre faltantes
            missing_parent_ids = all_parent_ids - set(tasks_info.keys())
            if missing_parent_ids:
                parent_tasks_info = self.task_gateway.get_tasks_info_with_parents(
                    list(missing_parent_ids)
                )
                tasks_info.update(parent_tasks_info)

        if not timesheet_lines:
            # Sin horas (p. ej. el filtro de proyectos no deja nada): Excel vacío
            return pd.DataFrame(
                columns=[
                    "empleado",
                    "proyecto",
                    "tarea",
                    "fecha",
                    "mes",
                    "año",
                    "cantidad",
                    "costo_por_hora",
                    "costo_por_hora_en_dolares",
                    "descripcion",
                    "fecha de carga",
                ]
            )

        df = pd.DataFrame(timesheet_lines)

        df["empleado"] = df["employee_id"].apply(lambda x: x[1])
        df["proyecto"] = df["project_id"].apply(lambda x: x[1])

        # Agregar columna de costo por hora si hay datos de precios disponibles
        if price_index:

            def get_cost_per_hour_for_row(row):
                employee_id = (
                    row["employee_id"][0]
                    if isinstance(row["employee_id"], list)
                    else row["employee_id"]
                )
                check_date = pd.to_datetime(row["date"]).date()
                return get_cost_for_date(employee_id, check_date, price_index)

            df["costo_por_hora"] = df.apply(get_cost_per_hour_for_row, axis=1)
        else:
            df["costo_por_hora"] = 0

        # Calcular la profundidad máxima de jerarquía para crear las columnas necesarias
        max_depth = self._get_max_hierarchy_depth(tasks_info) if tasks_info else 1

        # Crear funciones para extraer cada nivel de la jerarquía
        def get_task_hierarchy_level(task_id_field, level_index):
            if not isinstance(task_id_field, list) or len(task_id_field) == 0:
                return "-"

            task_id = task_id_field[0]
            if task_id not in tasks_info:
                # Si no tenemos info de la tarea, usar el nombre original como último nivel
                if level_index == 0:
                    return task_id_field[1] if len(task_id_field) > 1 else "-"
                return "-"

            hierarchy = self._build_task_hierarchy(tasks_info[task_id], tasks_info)
            if level_index < len(hierarchy):
                return hierarchy[level_index]
            return "-"

        # Agregar columnas dinámicas para cada nivel de jerarquía
        for i in range(max_depth):
            if i == 0:
                column_name = "tarea"
            else:
                column_name = f"subtarea_{i}"

            df[column_name] = df["task_id"].apply(
                lambda x: get_task_hierarchy_level(x, i)
            )

        # Si no hay jerarquía, mantener la columna tarea básica
        if max_depth == 0:
            df["tarea"] = df["task_id"].apply(
                lambda x: x[1] if isinstance(x, list) else "-"
            )

        df["tipo_licencia"] = df["task_id"].apply(
            lambda x: self._leave_type(x, tasks_info)
        )
        df["validada"] = df["validated"].apply(lambda x: "Sí" if x else "No")

        df["name"] = df["name"].apply(lambda x: "-" if x == "/" else x)

        # Extraer mes y año de la fecha
        df["mes"] = df["date"].apply(lambda x: pd.to_datetime(x).month)
        df["año"] = df["date"].apply(lambda x: pd.to_datetime(x).year)

        df = df.drop(
            columns=["employee_id", "project_id", "task_id", "id"], errors="ignore"
        )
        df = df.rename(
            columns={
                "date": "fecha",
                "unit_amount": "cantidad",
                "name": "descripcion",
                "create_date": "fecha de carga",
            }
        )

        # Construir lista de columnas base
        base_columns = (
            ["empleado", "proyecto", "tarea"]
            + [f"subtarea_{i + 1}" for i in range(max_depth - 1)]
            + ["fecha", "mes", "año", "cantidad"]
        )

        # Agregar columna de costo por hora si existe

        base_columns.append("costo_por_hora")

        base_columns.append("costo_por_hora_en_dolares")

        if self.dolar_value > 0:
            df["costo_por_hora_en_dolares"] = df["costo_por_hora"] / self.dolar_value
        else:
            df["costo_por_hora_en_dolares"] = 0

        # Agregar columnas finales
        base_columns.extend(["descripcion", "fecha de carga", "tipo_licencia", "validada"])

        reorder_columns = base_columns
        df = df.sort_values(by="empleado")
        df = df.sort_values(by="fecha")
        return df[reorder_columns]
