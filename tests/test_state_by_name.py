# SPDX-FileCopyrightText: 2026 Maja Massarini
# SPDX-License-Identifier: AGPL-3.0-only

"""The state is exported by name only (OnRedisMsg.on_appliance_updated).

A new state in automate-home must only add a value: there is no numeric
index that a new state could shift.
"""

import asyncio
import unittest
from types import SimpleNamespace

import home

from prometheus_exporter.__main__ import OnRedisMsg

player = home.appliance.sound.player


def _exporter(appliance):
    resources = SimpleNamespace(
        appliances=SimpleNamespace(find=lambda name: appliance)
    )
    return OnRedisMsg(resources, "localhost", 9091)


def _samples(exporter):
    return [
        sample
        for registry in exporter._registries.values()
        for metric in registry.collect()
        for sample in metric.samples
    ]


class TestStateByName(unittest.TestCase):
    def setUp(self):
        self.appliance = player.Appliance("Sonos Cucina", [])
        self.exporter = _exporter(self.appliance)

    def _receive(self, *events):
        new = player.Appliance("Sonos Cucina", [])
        for event in events:
            new.notify(event)
        asyncio.run(self.exporter.on_appliance_updated(new))

    def test_the_current_state_is_exported_by_name(self):
        self._receive(
            player.event.greeting.Event.On, home.event.presence.Event.On
        )

        current = [
            s.labels["home_sound_player_state"]
            for s in _samples(self.exporter)
            if s.name == "home_sound_player_state" and s.value == 1
        ]
        self.assertEqual(current, ["Greeting"])

    def test_every_state_is_a_label_value(self):
        self._receive(player.event.forced.Event.On)

        states = {
            s.labels["home_sound_player_state"]
            for s in _samples(self.exporter)
            if s.name == "home_sound_player_state"
        }
        self.assertIn("Greeting", states)
        self.assertIn("Off", states)

    def test_there_is_no_state_index(self):
        self._receive(player.event.forced.Event.On)

        names = {s.name for s in _samples(self.exporter)}
        self.assertFalse(
            [n for n in names if n.endswith("_state_index")], names
        )


if __name__ == "__main__":
    unittest.main()
