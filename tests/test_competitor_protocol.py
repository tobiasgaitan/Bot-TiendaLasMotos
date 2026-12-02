
import unittest
import sys
import os

# Add app to path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from app.services.ai_brain import CerebroIA

class MockConfigLoader:
    def get_config(self, key, default=None):
        return default

class TestCompetitorProtocol(unittest.TestCase):
    def setUp(self):
        self.cerebro = CerebroIA()
        # Mocking config_loader to avoid Firestore calls
        self.cerebro.config_loader = MockConfigLoader()
        self.cerebro._config_loader = MockConfigLoader()
        # [BOT-BUILD-PASO1-PRESENTATION-104] Aislamiento del techo de rebotes
        # del gate PASO 1 entre casos del mismo proceso.
        from app.services import paso1_gate
        paso1_gate.reset_paso1_gate_state()

    def test_determine_phase_blocks_competitor(self):
        """Verifica que el funnel NO avance a Fase 2 si hay una marca de competencia."""
        # Escenario: Tenemos nombre y ciudad, pero la moto es competencia (Boxer)
        prospect_data = {
            "nombre": "Pedro Picapiedra",
            "ciudad": "Bogotá",
            "moto_interest": "Boxer CT 100",
            "moto_confirmada": True,
            "forma_pago": "credito",
            "interest_confirmed_in_alternative": False
        }
        
        phase = self.cerebro._determine_funnel_phase(prospect_data)
        self.assertEqual(phase, "PHASE_1_PROFILING", "Debería bloquear el avance a Fase 2 por competencia.")

    def test_determine_phase_allows_friendly_brand(self):
        """Verifica que el funnel AVANCE a Fase 2 si la moto es de la casa (TVS)."""
        prospect_data = {
            "nombre": "Pedro Picapiedra",
            "ciudad": "Bogotá",
            "moto_interest": "TVS Apache 160",
            "moto_confirmada": True,
            "forma_pago": "credito",
            "interest_confirmed_in_alternative": False,
            # [BOT-BUILD-PASO1-PRESENTATION-104] PASO 1 ya entregado.
            "paso1_delivered_at": "2026-01-01T00:00:00Z",
            "paso1_delivered_moto": "TVS Apache 160",
        }
        
        phase = self.cerebro._determine_funnel_phase(prospect_data)
        self.assertEqual(phase, "PHASE_2_HABEAS_DATA", "Debería permitir el avance para marcas propias.")

    def test_determine_phase_allows_competitor_if_alternative_confirmed(self):
        """Verifica que el funnel AVANCE si el usuario confirmó interés en la alternativa."""
        prospect_data = {
            "nombre": "Pedro Picapiedra",
            "ciudad": "Bogotá",
            "moto_interest": "NKD 125", # Competencia
            "moto_confirmada": True,
            "forma_pago": "credito",
            "interest_confirmed_in_alternative": True, # Confirmado interés en alternativa
            # [BOT-BUILD-PASO1-PRESENTATION-104] PASO 1 ya entregado.
            "paso1_delivered_at": "2026-01-01T00:00:00Z",
            "paso1_delivered_moto": "NKD 125",
        }
        
        phase = self.cerebro._determine_funnel_phase(prospect_data)
        self.assertEqual(phase, "PHASE_2_HABEAS_DATA", "Debería permitir el avance si ya aceptó la alternativa.")

if __name__ == '__main__':
    unittest.main()
