# SPDX-FileCopyrightText: 2026 Maja Massarini
# SPDX-License-Identifier: AGPL-3.0-only

"""The exporter follows the configuration the brain publishes.

When a new revision removes an appliance, or changes its type, its
Pushgateway group is deleted: Prometheus would otherwise keep scraping its
last value for ever, and a type change would leave a series under the old
type's metric name.
"""

import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

import home

from prometheus_exporter.__main__ import OnRedisMsg

powermeter = home.appliance.sensor.powermeter
light = home.appliance.light.indoor.dimmerable


class TestConfigurationFromBrain(unittest.TestCase):
    def setUp(self):
        self.appliances = {}
        resources = SimpleNamespace(
            appliances=SimpleNamespace(find=self.appliances.__getitem__)
        )
        self.exporter = OnRedisMsg(resources, "http://pushgateway", 9091)
        for name in ("push_to_gateway", "delete_from_gateway"):
            patcher = mock.patch("prometheus_exporter.__main__." + name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def _load(self, *appliances):
        self.appliances.clear()
        self.appliances.update({a.name: a for a in appliances})
        asyncio.run(
            self.exporter.on_configuration_loaded(
                {"Collection": list(appliances)}
            )
        )

    def _receive(self, name, watts):
        new = powermeter.Appliance(name, [])
        new.notify(watts)
        asyncio.run(self.exporter.on_appliance_updated(new))

    def _deleted(self):
        return [
            c.kwargs["grouping_key"]["appliance"]
            for c in self.delete_from_gateway.call_args_list
        ]

    def test_the_first_configuration_deletes_nothing(self):
        self._load(powermeter.Appliance("misuratore pannelli", []))
        self.assertEqual([], self._deleted())

    def test_a_removed_appliance_is_forgotten(self):
        pannelli = powermeter.Appliance("misuratore pannelli", [])
        risultante = powermeter.Appliance("misuratore risultante", [])
        self._load(pannelli, risultante)
        self._receive("misuratore pannelli", 1200.0)
        self._receive("misuratore risultante", 300.0)

        self._load(powermeter.Appliance("misuratore risultante", []))

        self.assertEqual(["misuratore pannelli"], self._deleted())
        self.assertEqual(
            "automate_home", self.delete_from_gateway.call_args.kwargs["job"]
        )
        self.assertNotIn("misuratore pannelli", self.exporter._registries)
        self.assertIn("misuratore risultante", self.exporter._registries)

    def test_an_appliance_whose_type_changed_is_forgotten(self):
        self._load(powermeter.Appliance("prova", []))
        self._receive("prova", 10.0)

        self._load(light.Appliance("prova", []))

        self.assertEqual(["prova"], self._deleted())
        self.assertEqual({}, self.exporter._gauges)

    def test_an_unchanged_appliance_keeps_its_metrics(self):
        self._load(powermeter.Appliance("misuratore pannelli", []))
        self._receive("misuratore pannelli", 1200.0)

        self._load(powermeter.Appliance("misuratore pannelli", []))
        self._receive("misuratore pannelli", 1300.0)

        self.assertEqual([], self._deleted())
        self.assertEqual(1, len(self.exporter._gauges))

    def test_a_pushgateway_not_answering(self):
        self._load(powermeter.Appliance("misuratore pannelli", []))
        self.delete_from_gateway.side_effect = OSError("Connection refused")
        with self.assertLogs("prometheus_exporter.__main__", "ERROR") as logs:
            self._load()
        self.assertIn(
            "Failed to delete the metrics of misuratore pannelli",
            logs.output[0],
        )
