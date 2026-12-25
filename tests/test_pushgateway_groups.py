# SPDX-FileCopyrightText: 2026 Maja Massarini
# SPDX-License-Identifier: AGPL-3.0-only

"""Each appliance is pushed to its own Pushgateway group.

A push replaces the whole group it targets. With one group for every
appliance, the first push after a restart wiped the last value of every
appliance that hadn't sent anything yet (a power meter that only sends on
change could stay missing for hours). With one group per appliance, a push
only replaces that appliance's metrics.
"""

import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

import home

from prometheus_exporter.__main__ import OnRedisMsg

powermeter = home.appliance.sensor.powermeter


class TestPushgatewayGroups(unittest.TestCase):
    def setUp(self):
        self.appliances = {
            name: powermeter.Appliance(name, [])
            for name in ("misuratore pannelli", "misuratore risultante")
        }
        resources = SimpleNamespace(
            appliances=SimpleNamespace(find=self.appliances.__getitem__)
        )
        self.exporter = OnRedisMsg(resources, "http://pushgateway", 9091)
        patcher = mock.patch("prometheus_exporter.__main__.push_to_gateway")
        self.push = patcher.start()
        self.addCleanup(patcher.stop)

    def _receive(self, name, watts):
        new = powermeter.Appliance(name, [])
        new.notify(watts)
        asyncio.run(self.exporter.on_appliance_updated(new))

    @staticmethod
    def _pushed(call):
        return {
            (sample.name, sample.labels["appliance"], sample.value)
            for metric in call.kwargs["registry"].collect()
            for sample in metric.samples
        }

    def test_an_appliance_is_pushed_to_its_own_group(self):
        self._receive("misuratore pannelli", 1500.0)

        call = self.push.call_args
        self.assertEqual(call.args, ("http://pushgateway:9091",))
        self.assertEqual(call.kwargs["job"], "automate_home")
        self.assertEqual(
            call.kwargs["grouping_key"], {"appliance": "misuratore pannelli"}
        )

    def test_a_push_carries_only_its_appliance_metrics(self):
        self._receive("misuratore pannelli", 1500.0)
        self._receive("misuratore risultante", -300.0)

        first, second = self.push.call_args_list
        metric = "home_sensor_powermeter_float_value"
        self.assertEqual(
            self._pushed(first), {(metric, "misuratore pannelli", 1500.0)}
        )
        self.assertEqual(
            self._pushed(second), {(metric, "misuratore risultante", -300.0)}
        )

    def test_the_job_wide_group_is_deleted(self):
        with mock.patch(
            "prometheus_exporter.__main__.delete_from_gateway"
        ) as delete:
            self.exporter.delete_job_wide_group()

        delete.assert_called_once_with(
            "http://pushgateway:9091", job="automate_home"
        )


if __name__ == "__main__":
    unittest.main()
