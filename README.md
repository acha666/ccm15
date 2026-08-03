# Midea CCM15 for Home Assistant

A HACS-compatible custom integration forked from the official
[Home Assistant CCM15 integration](https://github.com/home-assistant/core/tree/dev/homeassistant/components/ccm15).

## Changes from upstream

- Packages the integration for installation through HACS.
- Defaults a missing fan speed to **Auto**.
- Prevents active HVAC modes from being sent with fan speed **Off**.
- Updates Home Assistant optimistically after an accepted command, then
  refreshes the authoritative CCM15 state after a 25-second settling period.
