"""Pair the specified classic Bluetooth address after flashing ATOM Translate on Windows."""

import argparse
import asyncio
from winrt.windows.devices.bluetooth import BluetoothDevice
from winrt.windows.devices.enumeration import (
    DeviceInformation,
    DevicePairingKinds,
    DevicePairingResultStatus,
)


async def pair(address):
    target = int(address.replace(":", ""), 16)
    device = await BluetoothDevice.from_bluetooth_address_async(target)
    if device is None:
        loop = asyncio.get_running_loop()
        found = asyncio.Event()
        selector = BluetoothDevice.get_device_selector_from_bluetooth_address(target)
        watcher = DeviceInformation.create_watcher_aqs_filter(selector)
        token = watcher.add_added(
            lambda sender, info: loop.call_soon_threadsafe(found.set)
        )
        watcher.start()
        try:
            await asyncio.wait_for(found.wait(), 20)
        finally:
            watcher.stop()
            watcher.remove_added(token)
        device = await BluetoothDevice.from_bluetooth_address_async(target)
        if device is None:
            raise RuntimeError("请打开 Windows 添加蓝牙设备窗口，选择 ATOM Translate")
    if device.device_information.pairing.is_paired:
        print("Already paired:", device.name)
        return
    custom = device.device_information.pairing.custom

    def accept(sender, args):
        if args.pairing_kind == DevicePairingKinds.CONFIRM_ONLY:
            args.accept()

    token = custom.add_pairing_requested(accept)
    try:
        result = await custom.pair_async(DevicePairingKinds.CONFIRM_ONLY)
        print(device.name, result.status.name)
        if result.status not in (
            DevicePairingResultStatus.PAIRED,
            DevicePairingResultStatus.ALREADY_PAIRED,
        ):
            raise RuntimeError("Windows pairing: " + result.status.name)
    finally:
        custom.remove_pairing_requested(token)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("address")
    asyncio.run(pair(parser.parse_args().address))
