# Midea CCM15 for Home Assistant

A custom integration for the Midea CCM15 AC controller, forked from the official
[Home Assistant CCM15 integration](https://github.com/home-assistant/core/tree/dev/homeassistant/components/ccm15).
It uses the same `ccm15` domain, so it replaces the official integration and
keeps existing config entries.

Requires Home Assistant 2026.11 or newer.

<!-- ha-marketplace:exclude-start -->
## Installation

In Home Assistant, go to **Settings > Marketplace**, select **Add from link**,
enter `https://github.com/acha666/ccm15`, install it, and restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

## Changes from upstream

- Updates Home Assistant optimistically after an accepted command and holds that
  state for 25 seconds, while polling continues for all units. The controller
  keeps reporting the old state for about 10 seconds, and every command carries
  the full unit state, so trusting it too early would make a quick second
  command undo the first one.
- Sends commands for the same unit one at a time, so they cannot undo each other.
- Reports failed or rejected commands as errors instead of ignoring them.
