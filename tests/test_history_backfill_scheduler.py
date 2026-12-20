import threading
import unittest
from unittest.mock import Mock, patch

import app as stock_app


class HistoryBackfillSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.lock = threading.Lock()
        self.state = {"running": False}
        self.rows = [{"symbol": "test", "ins_code": "123"}]

    def test_scan_is_deferred_and_running_work_is_not_duplicated(self):
        pending = Mock(return_value=self.rows)
        refresh = Mock()
        with patch.object(stock_app, "_stock_history_backfill_checks", {}), patch.object(
            stock_app.threading, "Thread"
        ) as worker:
            args = (self.rows, self.lock, self.state, pending, refresh, "test-history")
            self.assertTrue(stock_app.schedule_stock_history_backfill(*args))
            pending.assert_not_called()
            self.assertTrue(self.state["running"])
            self.assertFalse(stock_app.schedule_stock_history_backfill(*args))
            worker.assert_called_once()
            worker.call_args.kwargs["target"]()
            pending.assert_called_once_with(self.rows)
            refresh.assert_called_once_with(self.rows)
            self.assertFalse(self.state["running"])

    def test_complete_history_is_throttled_but_changed_universe_is_checked(self):
        pending = Mock(return_value=[])
        refresh = Mock()
        with patch.object(stock_app, "_stock_history_backfill_checks", {}), patch.object(
            stock_app.threading, "Thread"
        ) as worker, patch.object(stock_app.time, "monotonic", return_value=100) as clock:
            args = (self.rows, self.lock, self.state, pending, refresh, "test-history")
            stock_app.schedule_stock_history_backfill(*args)
            worker.call_args.kwargs["target"]()
            self.assertEqual(self.state["completed"], 1)
            self.assertFalse(stock_app.schedule_stock_history_backfill(*args))
            clock.return_value = 401
            self.assertTrue(stock_app.schedule_stock_history_backfill(*args))
            worker.call_args.kwargs["target"]()
            self.assertTrue(stock_app.schedule_stock_history_backfill(
                self.rows + [{"symbol": "new", "ins_code": "456"}], *args[1:]
            ))
            worker.call_args.kwargs["target"]()
            refresh.assert_not_called()

    def test_failed_scan_releases_worker_and_allows_retry(self):
        with patch.object(stock_app, "_stock_history_backfill_checks", {}), patch.object(
            stock_app.threading, "Thread"
        ) as worker:
            args = (self.rows, self.lock, self.state, Mock(side_effect=RuntimeError("scan")), Mock(), "test-history")
            stock_app.schedule_stock_history_backfill(*args)
            with self.assertLogs(stock_app.app.logger, level="ERROR"):
                worker.call_args.kwargs["target"]()
            self.assertFalse(self.state["running"])
            self.assertEqual(self.state["errors"], 1)
            self.assertTrue(stock_app.schedule_stock_history_backfill(*args))


if __name__ == "__main__":
    unittest.main()
