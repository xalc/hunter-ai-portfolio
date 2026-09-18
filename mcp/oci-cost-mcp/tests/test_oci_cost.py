import unittest
from unittest.mock import patch

from hermes_oci_cost import oci_usage, server


CAPACITY = {
    "boot_volume_sizes_gb": [50.0, 150.0],
    "block_volume_sizes_gb": [],
    "total_gb": 200.0,
    "compartments_checked": 1,
    "availability_domains_checked": 3,
}


class FreeTierTests(unittest.TestCase):
    def test_current_volumes_override_lagged_billing_estimate(self):
        rows = [{"skuName": "Block Volume - Free", "unit": "GB Months",
                 "computedQuantity": 97.311828}]
        with patch.object(server, "_block_capacity", return_value=CAPACITY), \
             patch.object(server, "_query", return_value={"items": rows}) as query:
            result = server.oci_free_tier_check()
        query.assert_called_once_with(["skuName", "unit"])
        block = next(item for item in result["items"] if item["service"] == "Block Storage")
        self.assertEqual(block["compared_usage"], 200.0)
        self.assertEqual(block["used_pct"], 100.0)
        self.assertEqual(block["remaining"], 0.0)
        self.assertEqual(block["status"], "critical")
        self.assertEqual(block["basis"], "current_configured_gb")
        self.assertEqual(block["boot_volume_sizes_gb"], [50.0, 150.0])
        self.assertEqual(block["billing_reference_gb_months"], 97.3118)

    def test_inventory_failure_does_not_treat_billing_as_capacity(self):
        rows = [{"skuName": "Block Volume - Free", "unit": "GB Months",
                 "computedQuantity": 97.311828}]
        with patch.object(server, "_block_capacity", side_effect=oci_usage.OciError("denied")), \
             patch.object(server, "_query", return_value={"items": rows}):
            result = server.oci_free_tier_check()
        block = next(item for item in result["items"] if item["service"] == "Block Storage")
        self.assertEqual(block["status"], "unknown")
        self.assertIsNone(block["used_pct"])
        self.assertEqual(result["errors"]["block_storage"], "denied")

    def test_billing_failure_preserves_current_block_capacity(self):
        with patch.object(server, "_block_capacity", return_value=CAPACITY), \
             patch.object(server, "_query", side_effect=oci_usage.OciError("timeout")):
            result = server.oci_free_tier_check()
        block = next(item for item in result["items"] if item["service"] == "Block Storage")
        self.assertEqual(block["used_pct"], 100.0)
        self.assertEqual(result["errors"]["billing"], "timeout")
        self.assertIn("Virtual Cloud Network", result["unknown_services"])

    def test_incompatible_and_missing_usage_are_unknown(self):
        rows = [{"skuName": "Outbound Data Transfer Zone 1", "unit": "GB Months",
                 "computedQuantity": 300}]
        with patch.object(server, "_block_capacity", return_value=CAPACITY), \
             patch.object(server, "_query", return_value={"items": rows}):
            result = server.oci_free_tier_check()
        by_service = {item["service"]: item for item in result["items"]}
        self.assertEqual(by_service["Virtual Cloud Network"]["status"], "unknown")
        self.assertIsNone(by_service["Virtual Cloud Network"]["used_pct"])
        self.assertEqual(by_service["Object Storage"]["status"], "unknown")
        self.assertFalse(by_service["Object Storage"]["present"])

    def test_outbound_gb_is_not_prorated(self):
        rows = [{"skuName": "Outbound Data Transfer Zone 1", "unit": "GB",
                 "computedQuantity": 9500}]
        with patch.object(server, "_block_capacity", return_value=CAPACITY), \
             patch.object(server, "_query", return_value={"items": rows}):
            result = server.oci_free_tier_check()
        outbound = next(item for item in result["items"] if item["service"] == "Virtual Cloud Network")
        self.assertEqual(outbound["compared_usage"], 9500)
        self.assertIsNone(outbound["daily_equivalent"])
        self.assertEqual(outbound["status"], "warning")

    def test_summary_queries_once(self):
        data = {"items": [{"service": "Compute", "computedAmount": 1.25,
                           "computedQuantity": 1, "unit": "OCPU Hours"}],
                "start": "2026-09-01", "end_inclusive": "2026-09-16",
                "currency": "USD", "tenancy": "test", "region": "test"}
        with patch.object(server, "_query", return_value=data) as query:
            result = server.oci_cost_summary()
        query.assert_called_once()
        self.assertEqual(result["total"], 1.25)


class ClientTests(unittest.TestCase):
    def test_volume_inventory_spans_compartments_and_domains(self):
        calls = []
        def listing(cfg, host, path, params, timeout=10):
            calls.append((path, params))
            if path.endswith("compartments"):
                return [{"id": "child", "lifecycleState": "ACTIVE"}]
            if path.endswith("availabilityDomains"):
                return [{"name": "AD-1"}, {"name": "AD-2"}]
            if path.endswith("bootVolumes") and params == {"compartmentId": "root", "availabilityDomain": "AD-1"}:
                return [{"id": "boot1", "sizeInGBs": 50, "lifecycleState": "AVAILABLE"}]
            if path.endswith("bootVolumes") and params == {"compartmentId": "root", "availabilityDomain": "AD-2"}:
                return [{"id": "boot2", "sizeInGBs": 150, "lifecycleState": "AVAILABLE"}]
            if path.endswith("volumes") and params == {"compartmentId": "child", "availabilityDomain": "AD-1"}:
                return [{"id": "block1", "sizeInGBs": 10, "lifecycleState": "AVAILABLE"},
                        {"id": "old", "sizeInGBs": 99, "lifecycleState": "TERMINATING"}]
            return []
        with patch.object(oci_usage, "list_oci_pages", side_effect=listing):
            result = oci_usage.fetch_block_capacity({}, "region", "root")
        self.assertEqual(result["boot_volume_sizes_gb"], [50.0, 150.0])
        self.assertEqual(result["block_volume_sizes_gb"], [10.0])
        self.assertEqual(result["total_gb"], 210.0)
        self.assertEqual(result["compartments_checked"], 2)
        self.assertEqual(len(calls), 10)  # compartments, ADs, and 2 x 2 x 2 volume lists

    def test_resource_list_pagination_is_complete(self):
        pages = [([{"id": "one"}], {"opc-next-page": "page2"}),
                 ([{"id": "two"}], {})]
        with patch.object(oci_usage, "_call", side_effect=pages) as call:
            rows = oci_usage.list_oci_pages({}, "host", "/path", {"compartmentId": "root"})
        self.assertEqual([row["id"] for row in rows], ["one", "two"])
        self.assertIn("page=page2", call.call_args.args[4])

    def test_invalid_ranges_are_structured_errors(self):
        for args in ({"start": "2026-09-01"}, {"days": -1},
                     {"start": "2026-09-20", "end": "2026-09-01"},
                     {"start": "bad", "end": "2026-09-01"}):
            with self.subTest(args=args), self.assertRaises(oci_usage.OciError):
                oci_usage.resolve_range(**args)

    def test_network_timeout_is_structured_error(self):
        with patch.object(oci_usage, "_sign", return_value={}), \
             patch.object(oci_usage.urllib.request, "urlopen", side_effect=TimeoutError):
            with self.assertRaisesRegex(oci_usage.OciError, "超时"):
                oci_usage._call({}, "GET", "example.invalid", "/test")

    def test_page_limit_does_not_silently_truncate(self):
        with patch.object(oci_usage, "_call", return_value=({"items": []}, {"opc-next-page": "more"})):
            with self.assertRaisesRegex(oci_usage.OciError, "分页超过"):
                oci_usage.fetch_usage({}, "test", "test", *oci_usage.resolve_range(days=1),
                                      "DAILY", ["service"])


if __name__ == "__main__":
    unittest.main()
