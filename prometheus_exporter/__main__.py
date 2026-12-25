#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Maja Massarini
# SPDX-License-Identifier: AGPL-3.0-only


import sys
import asyncio
import importlib
import inspect
import logging.config
import pkgutil

import home
import prometheus_exporter.conf
from prometheus_client import (
    CollectorRegistry,
    Enum,
    Gauge,
    delete_from_gateway,
    push_to_gateway,
)

sys.path.append("..")


class OnRedisMsg(home.builder.listener.OnRedisMsg):
    def __init__(
        self,
        home_resources,
        pushgateway_host,
        pushgateway_port,
        job_name="automate_home",
    ):
        self._home_resources = home_resources
        self._pushgateway_host = pushgateway_host
        self._pushgateway_port = pushgateway_port
        self._job_name = job_name
        self._logger = logging.getLogger(__name__)

        # One registry per appliance, pushed to its own Pushgateway group
        # (grouping key ``appliance``): a push replaces only that
        # appliance's metrics, so the others keep their last value when the
        # exporter restarts.
        self._registries = {}
        self._enums = {}
        self._gauges = {}
        self._state_values_cache = {}
        # the type of each appliance of the configuration in use
        self._types = {}

    @staticmethod
    def _metric_prefix(appliance):
        """Derive a Prometheus metric prefix from the appliance class module path.

        Strips the leading ``home.appliance.`` components and joins the rest
        with underscores, prefixed with ``home_``.

        Example: ``home.appliance.light.indoor.dimmerable``
        → ``home_light_indoor_dimmerable``
        """
        parts = appliance.__class__.__module__.split(".")
        return "home_" + "_".join(parts[2:])  # skip "home" and "appliance"

    def _discover_state_values(self, appliance_class):
        """Return a sorted list of state VALUE strings for *appliance_class*.

        Walks the ``<module>.state`` subpackage recursively, collects every
        ``VALUE`` class attribute that is a non-empty string (and not the
        default ``"None"``), and caches the result per appliance class.
        """
        if appliance_class in self._state_values_cache:
            return self._state_values_cache[appliance_class]

        state_pkg_name = f"{appliance_class.__module__}.state"
        values = set()

        try:
            state_pkg = importlib.import_module(state_pkg_name)
        except ImportError:
            self._state_values_cache[appliance_class] = []
            return []

        if not hasattr(state_pkg, "__path__"):
            self._state_values_cache[appliance_class] = []
            return []

        for _finder, submod_name, _ispkg in pkgutil.walk_packages(
            state_pkg.__path__, prefix=f"{state_pkg_name}."
        ):
            try:
                submod = importlib.import_module(submod_name)
                for _name, obj in inspect.getmembers(submod, inspect.isclass):
                    if not obj.__module__.startswith(state_pkg_name):
                        continue
                    val = getattr(obj, "VALUE", None)
                    if isinstance(val, str) and val not in ("None", ""):
                        values.add(val)
            except Exception:
                pass

        result = sorted(values)
        self._state_values_cache[appliance_class] = result
        return result

    def _registry(self, appliance_name):
        """Return the registry of *appliance_name*, creating it if needed."""
        if appliance_name not in self._registries:
            self._registries[appliance_name] = CollectorRegistry()
        return self._registries[appliance_name]

    def _get_or_create_enum(
        self, appliance_name, metric_name, description, states
    ):
        """Get or create an Enum metric for the given *states*.

        The state is exported by name, as the value of the label named like
        the metric (``home_sound_player_state{home_sound_player_state="Off"}``
        is 1 for the current state, 0 for the others). There is no numeric
        state index: a new state in automate-home only adds a label value,
        so nothing already recorded changes meaning.
        """
        key = (appliance_name, metric_name)
        if key not in self._enums:
            self._enums[key] = Enum(
                metric_name,
                description,
                labelnames=["appliance"],
                states=states,
                registry=self._registry(appliance_name),
            )
        return self._enums[key]

    def _get_or_create_gauge(self, appliance_name, metric_name, description):
        """Get or create a Gauge metric of *appliance_name*."""
        key = (appliance_name, metric_name)
        if key not in self._gauges:
            self._gauges[key] = Gauge(
                metric_name,
                description,
                labelnames=["appliance"],
                registry=self._registry(appliance_name),
            )
        return self._gauges[key]

    def _gateway_url(self):
        return f"{self._pushgateway_host}:{self._pushgateway_port}"

    def push_to_pushgateway(self, appliance_name):
        """Push the metrics of *appliance_name* to its Pushgateway group.

        The push replaces only the group ``job/<job>/appliance/<name>``:
        the other appliances' groups, and their last values, stay as they
        are.
        """
        try:
            push_to_gateway(
                self._gateway_url(),
                job=self._job_name,
                registry=self._registry(appliance_name),
                grouping_key={"appliance": appliance_name},
            )
            self._logger.debug(
                f"Pushed {appliance_name} metrics to Pushgateway at "
                f"{self._gateway_url()}"
            )
        except Exception as e:
            self._logger.error(f"Failed to push to Pushgateway: {e}")

    def delete_job_wide_group(self):
        """Delete the group keyed by the job only.

        Earlier versions pushed every appliance to that one group. Its
        series have the same labels as the per-appliance groups', so
        Prometheus would scrape every series twice.
        """
        try:
            delete_from_gateway(self._gateway_url(), job=self._job_name)
        except Exception as e:
            self._logger.error(f"Failed to delete the job-wide group: {e}")

    def forget(self, appliance_name):
        """Delete the Pushgateway group of *appliance_name*, and its
        metrics: Prometheus stops scraping its series."""
        self._registries.pop(appliance_name, None)
        for metrics in (self._enums, self._gauges):
            for key in [k for k in metrics if k[0] == appliance_name]:
                del metrics[key]
        try:
            delete_from_gateway(
                self._gateway_url(),
                job=self._job_name,
                grouping_key={"appliance": appliance_name},
            )
            self._logger.info(f"Deleted the metrics of {appliance_name}")
        except Exception as e:
            self._logger.error(
                f"Failed to delete the metrics of {appliance_name}: {e}"
            )

    async def on_configuration_loaded(self, appliances):
        """The brain published a new configuration: forget the appliances
        it no longer has, and those whose type changed (their metrics
        are named after the type).

        *appliances* are the new configuration's, by collection.
        """
        types = {
            appliance.name: type(appliance)
            for collection in appliances.values()
            for appliance in collection
        }
        gone = [
            name
            for name, kind in self._types.items()
            if types.get(name) is not kind
        ]
        self._types = types
        for name in gone:
            await asyncio.get_running_loop().run_in_executor(
                None, self.forget, name
            )

    async def on_appliance_updated(self, new_appliance):
        appliance = self._home_resources.appliances.find(new_appliance.name)
        old_state, new_state = appliance.update(new_appliance)

        prefix = self._metric_prefix(appliance)

        # Export the current state by name (an Enum metric) when the
        # appliance has named states (non-sensor appliances).
        state_values = self._discover_state_values(appliance.__class__)
        if state_values:
            current_value = appliance.state.VALUE
            if current_value in state_values:
                enum_metric = self._get_or_create_enum(
                    appliance.name,
                    f"{prefix}_state",
                    f"{appliance.__class__.__name__} state",
                    states=state_values,
                )
                enum_metric.labels(appliance=appliance.name).state(
                    current_value
                )
                self._logger.info(
                    f"Updated {prefix}_state"
                    f'{{appliance="{appliance.name}"}} = {current_value}'
                )

        # Export numeric measurements from float/int events (sensor appliances).
        for event in new_state - old_state:
            if isinstance(event, float):
                metric_name = f"{prefix}_float_value"
                gauge = self._get_or_create_gauge(
                    appliance.name,
                    metric_name,
                    f"{appliance.__class__.__name__} measurement",
                )
                gauge.labels(appliance=appliance.name).set(float(event))
                self._logger.info(
                    f"Updated {metric_name}"
                    f'{{appliance="{appliance.name}"}} = {event}'
                )
            elif isinstance(event, int) and not isinstance(event, bool):
                metric_name = f"{prefix}_int_value"
                gauge = self._get_or_create_gauge(
                    appliance.name,
                    metric_name,
                    f"{appliance.__class__.__name__} measurement",
                )
                gauge.labels(appliance=appliance.name).set(int(event))
                self._logger.info(
                    f"Updated {metric_name}"
                    f'{{appliance="{appliance.name}"}} = {event}'
                )

        await asyncio.get_running_loop().run_in_executor(
            None, self.push_to_pushgateway, appliance.name
        )

    async def on_performer_updated(self, performer, old_state, new_state):
        self._logger.debug(f"{old_state} {new_state}")
        performer.execute(old_state, new_state)


async def main(options):
    """Export the appliances of the configuration the brain runs, as it
    publishes it in Redis: no configuration file is read."""
    resources = home.builder.listener.BrainResources(
        None,
        # with Redis's password, from REDIS_PASSWORD (homino#211)
        home.redis.server.of(options),
        options.prometheus_exporter_node_name,
        options.prometheus_exporter_other_nodes_names,
        options.my_node_name,
    )
    on_redis_msg = OnRedisMsg(
        resources,
        options.prometheus_exporter_pushgateway_host,
        options.prometheus_exporter_pushgateway_port,
        options.prometheus_exporter_job_name,
    )
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, on_redis_msg.delete_job_wide_group)

    async def on_loaded(loaded):
        await on_redis_msg.on_configuration_loaded(loaded.appliances)
        loaded.redis_gateway.create_tasks(
            loop,
            on_redis_msg.on_appliance_updated,
            on_redis_msg.on_performer_updated,
        )

    await resources.start(on_loaded)
    try:
        await asyncio.Event().wait()
    finally:
        await resources.stop()


if __name__ == "__main__":
    options, _ = home.options.parser().parse_args()
    if options.configuration_file:
        options = home.configs.parse(vars(options), options.configuration_file)

    # Import plugins based on configuration
    if options.knx_usbhid or options.knxnet_ip:
        importlib.import_module("knx_plugin")
    if options.lifx:
        importlib.import_module("lifx_plugin")
    if options.sonos:
        importlib.import_module("soco_plugin")
    if options.somfy_sdn:
        importlib.import_module("somfy_sdn_plugin")
    if options.home_assistant:
        importlib.import_module("home_assistant_plugin")

    configuration = prometheus_exporter.conf.default_logging_configuration(
        options.logging_dir,
        logging_level=options.prometheus_exporter_logging_level,
    )
    logging.config.dictConfig(configuration)

    asyncio.run(main(options))
