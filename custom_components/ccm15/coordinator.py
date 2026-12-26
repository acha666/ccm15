"""Data update coordinator for CCM15."""

import asyncio
from collections import defaultdict
from copy import copy
import datetime as dt
import logging
import time
from typing import Any, override

from ccm15 import (
    CCM15Device,
    CCM15DeviceState,
    CCM15ReturnCode,
    CCM15SlaveDevice,
    TriState,
)
import httpx2

from homeassistant.components.climate import FAN_AUTO, FAN_OFF, SWING_ON, HVACMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    COMMAND_SETTLE_TIME,
    CONST_FAN_CMD_MAP,
    CONST_STATE_CMD_MAP,
    DEFAULT_INTERVAL,
    DEFAULT_TIMEOUT,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

type CCM15ConfigEntry = ConfigEntry[CCM15Coordinator]


class CCM15Coordinator(DataUpdateCoordinator[CCM15DeviceState]):
    """Class to coordinate multiple CCM15Climate devices."""

    def __init__(
        self, hass: HomeAssistant, entry: CCM15ConfigEntry, host: str, port: int
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=host,
            update_interval=dt.timedelta(seconds=DEFAULT_INTERVAL),
        )
        self._ccm15 = CCM15Device(
            host, port, DEFAULT_TIMEOUT, client=get_async_client(hass)
        )
        self._host = host
        # Accepted changes per slot that status.xml may not report yet, with
        # the time until which they take precedence over polled values.
        self._pending: dict[int, tuple[float, dict[str, Any]]] = {}
        self._command_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    def get_host(self) -> str:
        """Get the host."""
        return self._host

    @override
    async def _async_update_data(self) -> CCM15DeviceState:
        """Fetch data from the CCM15 controller."""
        try:
            state = await self._fetch_data()
        except httpx2.RequestError as err:
            raise UpdateFailed("Error communicating with Device") from err
        self._apply_pending(state)
        return state

    def _apply_pending(self, state: CCM15DeviceState) -> None:
        """Keep accepted changes until the controller had time to report them."""
        now = time.monotonic()
        for ac_index, (expires, changes) in list(self._pending.items()):
            if now >= expires:
                del self._pending[ac_index]
            elif (device := state.devices.get(ac_index)) is not None:
                for attribute, value in changes.items():
                    setattr(device, attribute, value)

    async def _fetch_data(self) -> CCM15DeviceState:
        """Get the current status of all AC devices."""
        return await self._ccm15.get_status_async()

    async def async_set_state(
        self, ac_index: int, data: CCM15SlaveDevice, **changes: Any
    ) -> None:
        """Send new target states and publish them once accepted."""
        # Every command carries the full unit state, so commands for one unit
        # must build on each other instead of overlapping.
        async with self._command_locks[ac_index]:
            await self._async_send_changes(ac_index, data, changes)

    async def _async_send_changes(
        self, ac_index: int, data: CCM15SlaveDevice, changes: dict[str, Any]
    ) -> None:
        """Send the unit state with the changes applied."""
        # Work on a copy so a failed command leaves the known state untouched.
        target = copy(data)
        for attribute, value in changes.items():
            setattr(target, attribute, value)
        # py_ccm15 sends Auto instead of Off for a running unit. Mirror that
        # here so the published state matches what was sent.
        if (
            target.ac_mode != CONST_STATE_CMD_MAP[HVACMode.OFF]
            and target.fan_mode == CONST_FAN_CMD_MAP[FAN_OFF]
        ):
            target.fan_mode = changes["fan_mode"] = CONST_FAN_CMD_MAP[FAN_AUTO]

        try:
            result = await self._ccm15.async_set_state(ac_index, target)
        except httpx2.RequestError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_failed"
            ) from err
        if result is CCM15ReturnCode.WRONG_PASSWORD:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="password_required"
            )
        if result is not CCM15ReturnCode.OK:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_failed"
            )

        # py_ccm15 keeps one instance per slot and also serves it when a poll
        # fails, so update that instance rather than replacing it.
        for attribute, value in changes.items():
            setattr(data, attribute, value)
        # The controller accepts commands immediately, but status.xml keeps
        # reporting the old state for several seconds. Publish the accepted
        # target now and hold it while regular polling continues.
        if ac_index in self._pending:
            changes = self._pending[ac_index][1] | changes
        self._pending[ac_index] = (time.monotonic() + COMMAND_SETTLE_TIME, changes)
        self.async_update_listeners()

    def get_ac_data(self, ac_index: int) -> CCM15SlaveDevice | None:
        """Get ac data from the ac_index."""
        # Slot indices can be sparse and reach >= 32, so look up by key.
        return self.data.devices.get(ac_index)

    async def async_set_hvac_mode(
        self, ac_index: int, data: CCM15SlaveDevice, hvac_mode: HVACMode
    ) -> None:
        """Set the HVAC mode."""
        _LOGGER.debug("Set Hvac[%s]='%s'", ac_index, str(hvac_mode))
        await self.async_set_state(
            ac_index, data, ac_mode=CONST_STATE_CMD_MAP[hvac_mode]
        )

    async def async_set_fan_mode(
        self, ac_index: int, data: CCM15SlaveDevice, fan_mode: str
    ) -> None:
        """Set the fan mode."""
        _LOGGER.debug("Set Fan[%s]='%s'", ac_index, fan_mode)
        await self.async_set_state(ac_index, data, fan_mode=CONST_FAN_CMD_MAP[fan_mode])

    async def async_set_swing_mode(
        self, ac_index: int, data: CCM15SlaveDevice, swing_mode: str
    ) -> None:
        """Set the swing mode."""
        _LOGGER.debug("Set Swing[%s]='%s'", ac_index, swing_mode)
        swing_on = swing_mode == SWING_ON
        await self.async_set_state(
            ac_index,
            data,
            desired_swing=TriState.from_bool(swing_on),
            is_swing_on=swing_on,
        )

    async def async_set_temperature(
        self,
        ac_index: int,
        data: CCM15SlaveDevice,
        temp: int,
        hvac_mode: HVACMode | None,
    ) -> None:
        """Set the target temperature mode."""
        _LOGGER.debug("Set Temp[%s]='%s'", ac_index, temp)
        changes: dict[str, Any] = {"temperature_setpoint": temp}
        if hvac_mode is not None:
            changes["ac_mode"] = CONST_STATE_CMD_MAP[hvac_mode]
        await self.async_set_state(ac_index, data, **changes)
