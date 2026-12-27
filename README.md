# automate-prometheus-exporter
[![Build](https://github.com/majamassarini/automate-prometheus-exporter/actions/workflows/build.yml/badge.svg?branch=main)](https://github.com/majamassarini/automate-prometheus-exporter/actions/workflows/build.yml)

The Prometheus exporter of [automate-home](https://github.com/majamassarini/automate-home):
it follows the appliances' changes the brain publishes in Redis, and
pushes each appliance's state and values to a Prometheus Pushgateway, for
Grafana boards.

## Installation

```shell
pip install git+https://github.com/majamassarini/automate-prometheus-exporter
python -m prometheus_exporter --configuration-file configuration.ini
```

It reads the brain's `configuration.ini`: Redis's address from `[project]`,
and its own section:

```ini
[prometheus_exporter]
node_name = prometheus-exporter
other_nodes_names = brain
pushgateway_host = http://pushgateway
pushgateway_port = 9091
job_name = automate_home
logging_level = INFO
```

## Metrics

Each metric is named after the appliance's type, `home_` and its module
path (`home_sound_player`, `home_light_indoor_dimmerable`), with the
appliance's name in the `appliance` label:

- **the state, by name**: `home_sound_player_state{appliance="bathroom player",
  home_sound_player_state="Fade In"}` is 1 for the current state and 0 for
  the others. There is no numeric index, so a new state in automate-home
  only adds a label value, and what was recorded keeps its meaning;
- **the values** a sensor reads: `home_sensor_thermometer_float_value`,
  `home_sensor_powermeter_float_value`, or `…_int_value`.

A Grafana state timeline shows each appliance's states over time, with a
query such as `max by (appliance, home_sound_player_state) (home_sound_player_state)`.

## Documentation

- [What you get for free](https://automate-home.readthedocs.io/en/latest/why.html#what-you-get-for-free): the metrics
  among what every appliance gets
- [automate-home](https://automate-home.readthedocs.io/en/latest/): appliances, wiring and homectl

## Contributing

Pull requests are welcome! Read [CONTRIBUTING.md](CONTRIBUTING.md) first: contributors accept the [Contributor License Agreement](https://github.com/majamassarini/automate-home/blob/main/CLA.md) once, by ticking a box in their first pull request.

## License

automate-prometheus-exporter is free software, licensed under the GNU Affero General Public License v3 (`AGPL-3.0-only`, see [LICENSE](LICENSE)). If you run a modified version for other people, for example as a service, you must offer them its source code. Versions published before this change keep their earlier license (GPL-3.0).

It is also available under a **commercial license**, for those who can't meet the AGPL's terms: contact the maintainer, Maja Massarini, through a GitHub issue.

The project follows the [REUSE](https://reuse.software) specification: every Python file starts with an SPDX header with the year it was created, and `REUSE.toml` covers the files that can't carry one.
