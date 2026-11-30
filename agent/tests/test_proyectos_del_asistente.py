"""Herramientas de proyectos del asistente de IA: solo los de la persona.

Antes `get_all_projects` y `search_project_by_name` listaban todos los proyectos
activos de la empresa (con la cuenta de servicio). Ahora usan los mismos que
`GET /projects/`: asignados vigentes, gerenciados o de los que es PM.
Datos simulados: no tocan Odoo.
"""

import json
from types import SimpleNamespace

from agent.tools import project_tools

_MIOS = [
    SimpleNamespace(id=1, name="Proyecto Alfa"),
    SimpleNamespace(id=2, name="Proyecto Beta"),
]


def _patch(monkeypatch):
    calls = []

    def fake_projects(employee_id):
        calls.append(employee_id)
        return _MIOS

    monkeypatch.setattr(project_tools, "_projects_for_employee", fake_projects)
    return calls


def _runtime(employee_id=7):
    return SimpleNamespace(context=SimpleNamespace(employee_id=employee_id))


def test_get_all_projects_lista_solo_los_de_la_persona(monkeypatch):
    calls = _patch(monkeypatch)

    result = json.loads(project_tools.get_all_projects.func(_runtime(7)))

    assert calls == [7]
    assert result["total"] == 2
    assert {p["name"] for p in result["projects"]} == {"Proyecto Alfa", "Proyecto Beta"}


def test_search_project_by_name_busca_solo_entre_los_de_la_persona(monkeypatch):
    calls = _patch(monkeypatch)

    result = json.loads(project_tools.search_project_by_name.func(_runtime(7), "alfa"))

    assert calls == [7]
    assert result["projects"][0]["id"] == 1
    assert all(p["id"] in (1, 2) for p in result["projects"])


def test_sin_proyectos_no_inventa_ninguno(monkeypatch):
    monkeypatch.setattr(project_tools, "_projects_for_employee", lambda e: [])

    assert project_tools.get_all_projects.func(_runtime()) == "No hay proyectos disponibles."


def test_projects_for_employee_usa_asignados_y_gerenciados(monkeypatch):
    monkeypatch.setattr(project_tools, "get_odoo_connection", lambda: object())

    class Employees:
        def __init__(self, c): pass
        def get_user_id_by_employee_id(self, employee_id):
            return 99

    class Assignments:
        def __init__(self, c): pass
        def get_employee_assigned_projects(self, employee_id):
            assert employee_id == 7
            return [SimpleNamespace(id=1, name="A")]
        def get_led_projects(self, user_id):
            assert user_id == 99
            return [SimpleNamespace(id=2, name="B")]

    monkeypatch.setattr(project_tools, "OdooEmployeeGateway", Employees)
    monkeypatch.setattr(project_tools, "OdooProjectAssignmentGateway", Assignments)

    assert [p.id for p in project_tools._projects_for_employee(7)] == [1, 2]
