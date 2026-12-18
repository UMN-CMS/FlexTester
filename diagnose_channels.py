#!/usr/bin/python
"""
ADS124 Channel Diagnostic Script
=================================
Probes all AIN channel combinations on the ADS124 ADC to discover
which channels form valid current loops through the flex cable.

This helps map out how the interposer routes signals between the
tileboard tester (J3) and the flex cable connector (J2).

Usage:
    python3 diagnose_channels.py

    Run with a flex cable plugged in. The script will:
    1. Source 500 uA through each possible IDAC channel
    2. Measure resistance across all pairs of other channels
    3. Report any pair that shows a reasonable resistance (0.5-200 ohms)

    Expected runtime: ~2-3 minutes
"""

from HwInterface.ADS124 import ADS124
import time
import sys

# All AIN channels on the ADS124S08
# AIN0-AIN11 are analog inputs, AIN12 is AINCOM
NUM_CHANNELS = 13

# Known signal names for BH configuration (for reference)
BH_CHANNEL_NAMES = {
    0: "IDAC4",
    1: "X_PWR_EN",
    2: "X_RESETb",
    3: "IDAC1",
    4: "VMON_REF0",
    5: "IDAC2",
    6: "WAGON_TYPE",
    7: "GND",
    8: "VMON_REF1",
    9: "IDAC3",
    10: "VMON_REF2",
    11: "IDAC5",
    12: "PROBE_DC (AINCOM)",
}

# Known BH measurements for comparison
BH_KNOWN_MEASUREMENTS = [
    {"idac": 3,  "mux_p": 4,  "mux_n": 12, "name": "VMON_REF0 -> PROBE_DC",    "expected": 64.5},
    {"idac": 0,  "mux_p": 1,  "mux_n": 2,  "name": "PWR_EN -> X_RESETb",       "expected": 12.1},
    {"idac": 5,  "mux_p": 8,  "mux_n": 6,  "name": "VMON_REF1 -> WAGON_TYPE",  "expected": 11.6},
    {"idac": 9,  "mux_p": 10, "mux_n": 12, "name": "VMON_REF2 -> PROBE_DC",    "expected": 39.5},
]

def init_chip():
    """Initialize the ADS124 identically to wagon_rtd.py"""
    chip = ADS124(bus=1, device=3)
    chip.wakeup()
    chip.reset()
    chip.reset_POR_flag()
    return chip

def configure_for_measurement(chip):
    """Set up the chip for resistance measurement (same as wagon_rtd.py)"""
    chip.ref_config(1)          # internal reference on
    chip.set_conv_delay(7)      # conversion delay
    chip.ref_input(0)           # REFP0, REFN0
    chip.set_gain(1, enable=False)  # bypass PGA
    chip.set_idac_current(500)  # 500 uA

def measure_resistance(chip, idac_ch, mux_p, mux_n):
    """
    Measure resistance using:
    - idac_ch: AIN channel to source 500 uA through (IDAC1)
    - mux_p: positive mux input
    - mux_n: negative mux input

    Returns resistance in ohms.
    """
    chip.set_idac_channel(idac_ch, 13)  # IDAC1 = idac_ch, IDAC2 = disconnected
    chip.setup_mux(mux_p, mux_n)
    result = chip.read_volts(vref=2000, ave=2)
    if isinstance(result, list):
        return result[0]
    return result

def run_known_bh_measurements(chip):
    """Run the 4 known BH measurement configurations for comparison"""
    print("\n" + "=" * 70)
    print("KNOWN BH MEASUREMENT CONFIGURATIONS")
    print("(Run these with BH cable to verify, or FH cable to compare)")
    print("=" * 70)
    print("{:<35} {:>10} {:>10}".format("Measurement", "Result (ohms)", "BH Expected"))
    print("-" * 60)

    configure_for_measurement(chip)

    for m in BH_KNOWN_MEASUREMENTS:
        r = measure_resistance(chip, m["idac"], m["mux_p"], m["mux_n"])
        status = "OK" if 0.5 < r < 70 else "OPEN/FAIL"
        print("{:<35} {:>10.2f} {:>10.1f}  {}".format(
            m["name"], r, m["expected"], status))

def scan_all_channels(chip):
    """
    Brute-force scan: try each AIN as IDAC source, measure across all
    other channel pairs. Report any that show a reasonable resistance.
    """
    print("\n" + "=" * 70)
    print("FULL CHANNEL SCAN")
    print("Sourcing 500 uA through each IDAC channel,")
    print("measuring resistance across all other channel pairs.")
    print("Only showing results with 0.5 < R < 200 ohms.")
    print("=" * 70)

    configure_for_measurement(chip)

    # Known IDAC channels on the tileboard: 0, 3, 5, 9, 11
    # But we'll try all channels as IDAC to be thorough
    idac_channels = [0, 3, 5, 9, 11]  # Known IDAC-wired channels first
    other_channels = [1, 2, 4, 6, 7, 8, 10, 12]  # Non-IDAC channels

    results = []
    total_measurements = len(idac_channels) * len(other_channels) * (len(other_channels) - 1) // 2
    measurement_count = 0

    print("\nScanning {} IDAC channels x {} mux pairs = {} measurements...".format(
        len(idac_channels), len(other_channels) * (len(other_channels) - 1) // 2,
        total_measurements))
    print("")

    for idac_ch in idac_channels:
        sys.stdout.write("IDAC on AIN{} ({})... ".format(
            idac_ch, BH_CHANNEL_NAMES.get(idac_ch, "?")))
        sys.stdout.flush()

        found_count = 0
        for i, mux_p in enumerate(other_channels):
            if mux_p == idac_ch:
                continue
            for mux_n in other_channels[i+1:]:
                if mux_n == idac_ch:
                    continue

                measurement_count += 1

                # Try both polarities
                r1 = measure_resistance(chip, idac_ch, mux_p, mux_n)

                if 0.5 < abs(r1) < 200:
                    results.append({
                        "idac": idac_ch,
                        "mux_p": mux_p,
                        "mux_n": mux_n,
                        "resistance": r1,
                    })
                    found_count += 1

                r2 = measure_resistance(chip, idac_ch, mux_n, mux_p)
                if 0.5 < abs(r2) < 200:
                    results.append({
                        "idac": idac_ch,
                        "mux_p": mux_n,
                        "mux_n": mux_p,
                        "resistance": r2,
                    })
                    found_count += 1

        print("{} valid readings found".format(found_count))

    # Print summary
    print("\n" + "=" * 70)
    print("RESULTS: {} valid resistance readings found".format(len(results)))
    print("=" * 70)

    if results:
        print("\n{:<8} {:<8} {:<8} {:>12}  {:<20} {:<20}".format(
            "IDAC", "MUX(+)", "MUX(-)", "R (ohms)",
            "IDAC Name (BH)", "Mux Names (BH)"))
        print("-" * 80)

        # Sort by IDAC channel, then resistance
        results.sort(key=lambda x: (x["idac"], abs(x["resistance"])))

        for r in results:
            idac_name = BH_CHANNEL_NAMES.get(r["idac"], "?")
            mux_p_name = BH_CHANNEL_NAMES.get(r["mux_p"], "?")
            mux_n_name = BH_CHANNEL_NAMES.get(r["mux_n"], "?")
            print("AIN{:<5} AIN{:<5} AIN{:<5} {:>12.2f}  {:<20} {} -> {}".format(
                r["idac"], r["mux_p"], r["mux_n"], r["resistance"],
                idac_name, mux_p_name, mux_n_name))
    else:
        print("\nNo valid resistance readings found!")
        print("Check that a flex cable is plugged in.")

    return results


def main():
    print("ADS124 Channel Diagnostic")
    print("=" * 70)
    print("Make sure a flex cable is plugged in before running!")
    print("")

    chip = init_chip()

    # First, run the known BH configurations
    run_known_bh_measurements(chip)

    # Then do the full channel scan
    results = scan_all_channels(chip)

    chip.powerdown()

    print("\nDiagnostic complete.")


if __name__ == "__main__":
    main()
