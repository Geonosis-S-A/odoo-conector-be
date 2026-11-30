import pytest
from unittest.mock import Mock
from datetime import date
from app.timesheet_line.application.use_cases.edit_timesheet import EditTimesheetUseCase
from app.timesheet_line.api.schemas import EditTimesheetRequest
from app.timesheet_line.domain.models import DetailedTimesheetLine, TimesheetLine
from app.project.domain.models import Project
from app.timesheet_line.application.excepctions.exceptions import (
    DailyHoursLimitExceededError,
    InvalidHoursError,
    TimesheetNotFoundError,
    TimesheetNotOwnedError,
    TimesheetEditError,
)


class TestEditTimesheetUseCase:
    @pytest.fixture
    def mock_gateway(self):
        """Fixture que proporciona un gateway mockeado."""
        gw = Mock()
        gw.all.return_value = []  # sin otras horas cargadas ese día
        return gw

    @pytest.fixture
    def use_case(self, mock_gateway):
        """Fixture que proporciona el caso de uso con el gateway mockeado."""
        return EditTimesheetUseCase(mock_gateway, requester_employee_id=1)

    def test_edit_timesheet_success(self, use_case, mock_gateway):
        """Test que verifica la edición exitosa de una línea de timesheet."""
        # Arrange
        request = EditTimesheetRequest(
            id=1,
            name="Test Timesheet",
            employee_id=1,
            project_id=1,
            hours=4.0,
            date=date(2024, 3, 20),
            validated=False,  # Campo obligatorio
        )

        # Mock de la respuesta del gateway
        mock_gateway.get_by_id.return_value = DetailedTimesheetLine(
            id=1,
            name="Old Name",
            employee_id=1,
            project=Project(id=1, name="Test Project"),
            task=None,
            hours=8.0,
            date=date(2024, 3, 20),
            validated=False,
        )
        mock_gateway.update.return_value = True

        # Act
        result = use_case.execute(request)

        # Assert
        assert result is True
        mock_gateway.get_by_id.assert_called_once_with(1)
        mock_gateway.update.assert_called_once()

        # Verificar que se llamó a update con los datos correctos
        update_call_args = mock_gateway.update.call_args[0][0]
        assert isinstance(update_call_args, TimesheetLine)
        assert update_call_args.id == 1
        assert update_call_args.name == "Test Timesheet"
        assert update_call_args.hours == 4.0

    def test_edit_timesheet_success_with_validated_true(self, use_case, mock_gateway):
        """Test que verifica la edición exitosa de una línea de timesheet validada (el use case no tiene restricciones)."""
        # Arrange
        request = EditTimesheetRequest(
            id=1,
            name="Test Timesheet",
            employee_id=1,
            project_id=1,
            hours=4.0,
            date=date(2024, 3, 20),
            validated=True,  # Timesheet validado
        )

        # Mock de la respuesta del gateway
        mock_gateway.get_by_id.return_value = DetailedTimesheetLine(
            id=1,
            name="Old Name",
            employee_id=1,
            project=Project(id=1, name="Test Project"),
            task=None,
            hours=8.0,
            date=date(2024, 3, 20),
            validated=True,
        )
        mock_gateway.update.return_value = True

        # Act
        result = use_case.execute(request)

        # Assert - El use case no tiene restricciones de autorización
        assert result is True
        mock_gateway.get_by_id.assert_called_once_with(1)
        mock_gateway.update.assert_called_once()

    def test_edit_timesheet_negative_hours(self, use_case):
        """Test que verifica que no se pueden editar horas negativas."""
        # Arrange
        request = EditTimesheetRequest(
            id=1,
            name="Test Timesheet",
            employee_id=1,
            project_id=1,
            hours=-1.0,  # Horas negativas
            date=date(2024, 3, 20),
            validated=False,  # Campo obligatorio
        )

        # Act & Assert
        with pytest.raises(
            InvalidHoursError, match="Las horas no pueden ser negativas"
        ):
            use_case.execute(request)

    def test_edit_timesheet_not_found(self, use_case, mock_gateway):
        """Test que verifica el error cuando no se encuentra la línea a editar."""
        # Arrange
        request = EditTimesheetRequest(
            id=999,  # ID inexistente
            name="Test Timesheet",
            employee_id=1,
            project_id=1,
            hours=4.0,
            date=date(2024, 3, 20),
            validated=False,  # Campo obligatorio
        )

        # Mock de la respuesta del gateway - ahora devuelve None en lugar de lanzar excepción
        mock_gateway.get_by_id.return_value = None

        # Act & Assert
        with pytest.raises(
            TimesheetNotFoundError,
            match="No se encontraron las líneas de timesheet con IDs: \\[999\\]",
        ):
            use_case.execute(request)

    def test_edit_timesheet_update_fails(self, use_case, mock_gateway):
        """Test que verifica el comportamiento cuando falla la actualización."""
        # Arrange
        request = EditTimesheetRequest(
            id=1,
            name="Test Timesheet",
            employee_id=1,
            project_id=1,
            hours=4.0,
            date=date(2024, 3, 20),
            validated=False,  # Campo obligatorio
        )

        # Mock de la respuesta del gateway
        mock_gateway.get_by_id.return_value = DetailedTimesheetLine(
            id=1,
            name="Old Name",
            employee_id=1,
            project=Project(id=1, name="Test Project"),
            task=None,
            hours=8.0,
            date=date(2024, 3, 20),
            validated=False,
        )
        mock_gateway.update.return_value = False

        # Act & Assert
        with pytest.raises(
            TimesheetEditError, match="Error al editar la línea de timesheet con ID 1"
        ):
            use_case.execute(request)

        mock_gateway.get_by_id.assert_called_once_with(1)
        mock_gateway.update.assert_called_once()

    def test_edit_timesheet_update_exception(self, use_case, mock_gateway):
        """Test que verifica el comportamiento cuando update lanza una excepción."""
        # Arrange
        request = EditTimesheetRequest(
            id=1,
            name="Test Timesheet",
            employee_id=1,
            project_id=1,
            hours=4.0,
            date=date(2024, 3, 20),
            validated=False,  # Campo obligatorio
        )

        # Mock de la respuesta del gateway
        mock_gateway.get_by_id.return_value = DetailedTimesheetLine(
            id=1,
            name="Old Name",
            employee_id=1,
            project=Project(id=1, name="Test Project"),
            task=None,
            hours=8.0,
            date=date(2024, 3, 20),
            validated=False,
        )
        mock_gateway.update.side_effect = ValueError("ID requerido")

        # Act & Assert
        with pytest.raises(
            TimesheetEditError, match="Error al editar la línea de timesheet con ID 1"
        ):
            use_case.execute(request)

        mock_gateway.get_by_id.assert_called_once_with(1)
        mock_gateway.update.assert_called_once()


class TestTopeDeHorasPorDiaEnEdicion:
    """Al editar tampoco se puede superar el máximo de 24 h por día."""

    def _setup(self, otras_horas):
        gw = Mock()
        gw.get_by_id.return_value = Mock(employee_id=1)
        gw.update.return_value = True
        # La línea editada (id=1) también viene en el día: no debe contarse.
        gw.all.return_value = [Mock(id=1, hours=8.0)] + [
            Mock(id=100 + i, hours=h) for i, h in enumerate(otras_horas)
        ]
        return EditTimesheetUseCase(gw, requester_employee_id=1), gw

    def _req(self, hours):
        return EditTimesheetRequest(
            id=1,
            name="x",
            employee_id=1,
            project_id=1,
            hours=hours,
            date=date(2024, 3, 20),
            validated=False,
        )

    def test_no_cuenta_la_propia_linea(self):
        use_case, gw = self._setup(otras_horas=[16])
        assert use_case.execute(self._req(8.0)) is True  # 16 + 8 = 24

    def test_supera_el_tope_con_otras_lineas(self):
        use_case, gw = self._setup(otras_horas=[16])
        with pytest.raises(DailyHoursLimitExceededError):
            use_case.execute(self._req(9.0))
        gw.update.assert_not_called()


class TestEditTimesheetOwnership:
    """Solo se editan las horas propias (antes el PUT no validaba propiedad)."""

    @staticmethod
    def _gateway(line_owner: int):
        gw = Mock()
        gw.all.return_value = []
        gw.get_by_id.return_value = DetailedTimesheetLine(
            id=1,
            name="x",
            employee_id=line_owner,
            project=Project(id=1, name="P"),
            task=None,
            hours=8.0,
            date=date(2024, 3, 20),
            validated=False,
        )
        gw.update.return_value = True
        return gw

    @staticmethod
    def _req(employee_id: int):
        return EditTimesheetRequest(
            id=1,
            name="x",
            employee_id=employee_id,
            project_id=1,
            hours=4.0,
            date=date(2024, 3, 20),
            validated=False,
        )

    def test_no_puede_editar_una_linea_ajena(self):
        gw = self._gateway(line_owner=2)
        with pytest.raises(TimesheetNotOwnedError):
            EditTimesheetUseCase(gw, requester_employee_id=1).execute(self._req(1))
        gw.update.assert_not_called()

    def test_no_puede_pasar_su_linea_a_otra_persona(self):
        gw = self._gateway(line_owner=1)
        with pytest.raises(TimesheetNotOwnedError):
            EditTimesheetUseCase(gw, requester_employee_id=1).execute(self._req(2))
        gw.update.assert_not_called()

    def test_no_puede_reasignar_una_linea_ajena_a_si_mismo_ni_al_de_servicio(self):
        # Línea de otra persona, body con el id del que edita: la línea sigue siendo ajena.
        gw = self._gateway(line_owner=2)
        with pytest.raises(TimesheetNotOwnedError):
            EditTimesheetUseCase(gw, requester_employee_id=1).execute(self._req(1))

    def test_edita_su_propia_linea_con_una_sola_lectura_a_odoo(self):
        gw = self._gateway(line_owner=1)
        assert EditTimesheetUseCase(gw, requester_employee_id=1).execute(self._req(1))
        gw.get_by_id.assert_called_once_with(1)
        gw.update.assert_called_once()
