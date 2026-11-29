import math
import unittest

from dect_cmdp.model import (
    QueueCapacities,
    QueueState,
    data_units_required,
    h4dx_service_units,
    h4dx_size_bytes,
    image_incomplete_probability,
    queue_pressure,
    records_required,
    successful_goodput_bps,
    uart_serialization_ms,
)


class ModelEquationTests(unittest.TestCase):
    def test_h4dx_size_at_paper_aggregation(self):
        self.assertEqual(h4dx_size_bytes(10), 648)

    def test_fragmentation_and_aggregation(self):
        self.assertEqual(records_required(541), 11)
        self.assertEqual(data_units_required(541, 10), 2)

    def test_uart_serialization(self):
        self.assertAlmostEqual(uart_serialization_ms(9216), 100.0, places=9)

    def test_goodput_and_loss_probability(self):
        self.assertEqual(successful_goodput_bps(1_000_000, 0.98), 980_000)
        self.assertAlmostEqual(image_incomplete_probability(0.99, 3), 1 - 0.99**3)

    def test_service_is_bounded_by_request_pacing(self):
        service = h4dx_service_units(10_000_000, 1.0, 648, 0.0021)
        self.assertEqual(service, 476)

    def test_queue_pressure_uses_largest_normalized_queue(self):
        state = QueueState(1024, 32, 12_288)
        capacities = QueueCapacities(2048, 128, 16_384)
        self.assertTrue(math.isclose(queue_pressure(state, capacities), 0.75))


if __name__ == "__main__":
    unittest.main()

