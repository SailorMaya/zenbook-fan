# zenbook-fan

<img src="assets/banner.png" alt="zenbook-fan">

A working fan curve for the **ASUS ZenBook UX533FN** (i5-8265U, MX150) on Linux. Install it with one command. All it needs is Python, which the installer gets from your distro if it's missing.

```sh
curl -fsSL https://raw.githubusercontent.com/SailorMaya/zenbook-fan/main/install.sh | sudo sh
```

On this laptop the fan can stay off even when the CPU gets hot, and the usual Linux fan tools can't control it. zenbook-fan runs your own fan curve on it instead.

## The problem

Linux's `asus` hwmon driver only gives this laptop's fan a `fan1_input` (which reads 0, even with the fan running) and a `pwm1_enable` mode switch. There is no `pwm1`, so tools that control fans through hwmon, like fancontrol or CoolerControl, can see the fan but have nothing to set a speed with.

## How it works

The ASUS embedded controller (EC) has a private fan-control channel on I/O ports `0x25C`/`0x25D`, separate from the normal ACPI EC. Through it you can switch the fans to manual mode, set a duty (0–255), read the tachometer, and hand the fans back to the EC's own curve.

`zenbook-fan` is a single Python script that talks to that channel through `/dev/port`:

```
CPU package temperature (coretemp)
        │
        ▼
zenbook-fan run   ── your curve, plus hysteresis so the fan doesn't hunt
        │  duty 0–100 %
        ▼
EC ports 0x25C/0x25D  ── manual mode, duty
        │
        ▼
      the fan
```

- **Speeding up** happens right away.
- **Slowing down** waits until the CPU is 6 °C cooler than when the speed was last set, and stays that way for 30 s.
- **Small changes** under 15 % are skipped, except to 0 % or 100 %.
- **At 95 °C** it goes to full speed immediately.
- **The EC gets the fan back** every time zenbook-fan stops, crashes, or can't read the temperature. A systemd `ExecStopPost` runs `zenbook-fan auto` too. So the fan is never stuck at a fixed speed.
- **If the EC takes the fan back** (after a suspend, for example), zenbook-fan notices within about 10 s and sets it again.

The protocol was reverse engineered by Keyitdev for [asus-fan-control-ec](https://github.com/Keyitdev/asus-fan-control-ec) (see its [HOW-IT-WORKS.md](https://github.com/Keyitdev/asus-fan-control-ec/blob/main/HOW-IT-WORKS.md)). zenbook-fan is an independent implementation and doesn't need that tool installed.

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/SailorMaya/zenbook-fan/main/install.sh | sudo sh
```

The installer:

1. checks that this is an ASUS laptop on the tested list, and that the kernel isn't locked down (Secure Boot blocks direct port access)
2. installs `python3` from your distro if it's missing (pacman, apt, dnf or zypper)
3. runs `zenbook-fan check`. That one checks that the EC answers the fan protocol the way it should, and that no other program is already controlling the fan. Then it spins the fan to 60 % for a few seconds and reads the tachometer back. If anything is off, it stops before installing anything, and the EC keeps the fan.
4. installs `/usr/local/bin/zenbook-fan`, `/etc/zenbook-fan.conf` (it keeps yours on a reinstall) and `zenbook-fan.service`, and starts the service, also at every boot

Running it again updates zenbook-fan. To install from a clone instead:

```sh
git clone https://github.com/SailorMaya/zenbook-fan
sudo sh zenbook-fan/install.sh
```

**Other ASUS models:** the installer only goes ahead on tested models. If your ASUS laptop has the same problem, you can try it with `--force`. The spin test still has to pass, so nothing gets installed if the fan doesn't respond:

```sh
curl -fsSL https://raw.githubusercontent.com/SailorMaya/zenbook-fan/main/install.sh | sudo sh -s -- --force
```

If it works, please open an issue with your model so it can go on the list.

## Use

```sh
zenbook-fan status            # temperature, fan speed, who controls the fan
sudo zenbook-fan check        # the support check and spin test
sudo zenbook-fan set 60       # a fixed speed (stop the service first)
sudo zenbook-fan auto         # hand the fan back to the EC
journalctl -u zenbook-fan     # each speed change is logged
```

## The curve

Edit `/etc/zenbook-fan.conf`, then run `sudo systemctl restart zenbook-fan`. The default is the curve that works well on this laptop:

| CPU °C | ≤ 50 | 55.7 | 64.3 | 69.9 | 80 | 90 | 95 | 100 |
|---|---|---|---|---|---|---|---|---|
| fan % | 0 | 10 | 30 | 52 | 80 | 92 | 96 | 100 |

```ini
curve = 50:0 55.7:10 64.3:30 69.9:52 80:80 90:92 95:96 100:100
min_change = 15       # %
down_temp_drop = 6    # °C
down_delay = 30       # s
panic_temp = 95       # °C
interval = 1          # s
sensor = auto         # coretemp package temperature, or a path to a *_input file
```

## Uninstall

```sh
curl -fsSL https://raw.githubusercontent.com/SailorMaya/zenbook-fan/main/install.sh | sudo sh -s -- --uninstall
```

This hands the fan back to the EC and removes everything except `/etc/zenbook-fan.conf`. To remove that too:

```sh
curl -fsSL https://raw.githubusercontent.com/SailorMaya/zenbook-fan/main/install.sh | sudo sh -s -- --purge
```

## Notes

- The EC reports two fans. On the UX533FN only `fan1` has a tachometer. zenbook-fan sets both, like the EC does.
- It's only x86_64 and only systemd.
- Using a GPU-heavy load? The curve follows the CPU temperature. On the UX533FN the CPU and the MX150 share the heatsink, so that's usually enough.

## Credits

- The EC fan protocol was found and documented by Keyitdev in [asus-fan-control-ec](https://github.com/Keyitdev/asus-fan-control-ec).
- Set up by [SailorMaya](https://github.com/SailorMaya), written together with [Claude](https://claude.com/claude-code) (Anthropic).

## License

[MIT](LICENSE)
