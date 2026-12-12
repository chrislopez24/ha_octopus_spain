#!/usr/bin/env python3
"""Verify production mappings and the 35-day Madrid dashboard without requiring Home Assistant."""

from __future__ import annotations

if __package__:
    from . import probe_octopus_endpoints as probe
    from . import smoke_test_api as smoke
else:
    import probe_octopus_endpoints as probe
    import smoke_test_api as smoke


async def verify(client: probe.ProbeClient) -> int:
    """Check the integration's current operations without additional exploratory requests."""

    report = await probe.collect_report(client, exploratory=False)
    exit_code = probe.print_status(report)
    for section in ("selection", "mapping"):
        for key, value in report.get(section, {}).items():
            print(f"{section}.{key}", value)
    return exit_code


async def main() -> int:
    return await smoke.run(verify, probe.ProbeClient)


if __name__ == "__main__":
    smoke.cli(__doc__, main)
