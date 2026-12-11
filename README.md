# PeakPilot for Home Assistant (beta)

Lets [PeakPilot](https://peakpilot.co.uk) run your home battery through Home Assistant, on your home
network. PeakPilot plans when to export at peak prices, when to charge on cheap rates and what to do in
Octopus sessions. This integration carries the plan out through your battery's own Home Assistant
integration, and sends your readings back so the PeakPilot app shows what your battery is doing.

**Batteries in this beta:**

- **SolarEdge with a battery**, through Home Assistant's SolarEdge Modbus integration (built in from
  2026.10) or the HACS *SolarEdge Modbus Multi* integration. Your installer needs to switch on Modbus TCP.
- **Huawei LUNA2000**, through the HACS *Huawei Solar* integration, set up with "Elevate permissions"
  so it can force charge and discharge.

## Setting up

1. In PeakPilot, open **Account**, choose **Home Assistant** as your battery and save, then make a
   Home Assistant token.
2. Add this repository to HACS as a custom repository (Integration), install **PeakPilot** and restart
   Home Assistant.
3. Go to **Settings → Devices & services → Add integration → PeakPilot**, paste the token and pick your
   battery. Check the sensors and controls it has filled in for you.

Full guide: https://peakpilot.co.uk/guides/home-assistant/

The source of this integration lives in the main PeakPilot repository (`home-assistant/`) and is copied here for HACS.

## What it does, and what it never does

- Every 30 seconds it sends PeakPilot your battery level and power readings, and gets your plan back.
  It only connects out to app.peakpilot.co.uk, so nothing needs opening on your router.
- It only changes your battery's settings when what the battery should do changes (plus a refresh every
  50 minutes), because inverter settings are stored in flash memory.
- If PeakPilot can't be reached it keeps running the plan it has for up to 24 hours, then hands the
  battery back to its normal self-use.
- Turn off **Let PeakPilot run the battery**, or remove the integration, and your battery goes straight
  back to its own settings.
- On Huawei, each forced charge or discharge lasts 60 minutes at most, so if Home Assistant stops the
  battery goes back to normal on its own within the hour.

## Development

The plan logic is in `custom_components/peakpilot/core.py`, which has no Home Assistant imports (the
PeakPilot app's tests cover it too). The integration's own tests use Home Assistant's test kit:

```bash
pip install -r requirements_test.txt
python -m pytest -q
```
