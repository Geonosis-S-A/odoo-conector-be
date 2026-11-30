"""`prepare_summary` rechaza el pedido que supera el máximo de horas por día o que
es de un proyecto sin asignación ANTES de mostrar el resumen a aprobar (antes solo
fallaba al crear, ya aprobado). Datos simulados: no tocan Odoo."""

import json
from types import SimpleNamespace

from agent.tools import project_tools


class _FakeTasks:
    def __init__(self, c): pass
    def get_project_by_id(self, pid):
        return SimpleNamespace(name="Proyecto X")
    def get_tasks_info_with_parents(self, ids):
        return {}


class _FakeTimesheets:
    existing = 0.0
    def __init__(self, c): pass
    def all(self, **kwargs):
        return [SimpleNamespace(hours=self.existing)] if self.existing else []


class _FakeAssignments:
    assigned = True
    def __init__(self, c): pass
    def is_employee_assigned(self, employee_id, project_id, on_date):
        return self.assigned
    def get_project_approvers(self, project_ids):
        return {}
    def get_project_name(self, project_id):
        return "Proyecto X"
    def get_assignment_start_date(self, employee_id, project_id):
        return None


class _FakeEmployees:
    def __init__(self, c): pass
    def get_user_id_by_employee_id(self, employee_id):
        return None


def _run(monkeypatch, entries, existing=0.0, assigned=True):
    _FakeTimesheets.existing = existing
    _FakeAssignments.assigned = assigned
    monkeypatch.setattr(project_tools, "get_odoo_connection", lambda: object())
    monkeypatch.setattr(project_tools, "OdooTaskGateway", _FakeTasks)
    monkeypatch.setattr(project_tools, "OdooTimesheetLineGateway", _FakeTimesheets)
    monkeypatch.setattr(project_tools, "OdooProjectAssignmentGateway", _FakeAssignments)
    monkeypatch.setattr(project_tools, "OdooEmployeeGateway", _FakeEmployees)
    monkeypatch.setattr(
        project_tools, "build_summary_from_entries", lambda *a, **k: "RESUMEN"
    )
    runtime = SimpleNamespace(context=SimpleNamespace(employee_id=7))
    return json.loads(
        project_tools.prepare_summary.func(runtime, json.dumps(entries))
    )


def _entry(hours, day="2026-11-02"):
    return {"project_id": 55, "task_id": None, "hours": hours, "date_str": day}


def test_dentro_del_tope_devuelve_el_resumen(monkeypatch):
    result = _run(monkeypatch, [_entry(8.0)])
    assert result["success"] is True
    assert result["resumen_para_mostrar"] == "RESUMEN"


def test_mas_de_24_horas_en_un_dia_se_rechaza_antes_del_resumen(monkeypatch):
    result = _run(monkeypatch, [_entry(30.0)])
    assert result["success"] is False
    assert result["error"] == "Máximo de horas por día superado"
    assert "24" in result["message"]
    assert "resumen_para_mostrar" not in result


def test_suma_de_varias_entradas_del_mismo_dia(monkeypatch):
    result = _run(monkeypatch, [_entry(16.0), _entry(10.0)])
    assert result["success"] is False
    assert result["error"] == "Máximo de horas por día superado"


def test_cuenta_lo_ya_cargado_ese_dia(monkeypatch):
    result = _run(monkeypatch, [_entry(8.0)], existing=20.0)
    assert result["success"] is False
    assert "20" in result["message"]


def test_mismas_horas_en_dias_distintos_no_se_suman(monkeypatch):
    result = _run(monkeypatch, [_entry(20.0, "2026-11-02"), _entry(20.0, "2026-11-03")])
    assert result["success"] is True


def test_proyecto_sin_asignacion_se_rechaza_antes_del_resumen(monkeypatch):
    result = _run(monkeypatch, [_entry(8.0)], assigned=False)
    assert result["success"] is False
    assert result["error"] == "Sin asignación al proyecto"
    assert "Proyecto X" in result["message"]
    assert "resumen_para_mostrar" not in result
