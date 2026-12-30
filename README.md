# zenbook-fan

<img src="assets/banner.png" alt="zenbook-fan">

A working fan curve for the **ASUS ZenBook UX533FN** (i5-8265U, MX150) on Linux. Install it with one command. All it needs is Python 3.8 or newer, which the installer gets from your distro if it's missing.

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
CPU package temperature (coretemp, or k10temp on AMD)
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
2. installs `python3` from your distro if it's missing (pacman, apt, dnf or zypper), and needs 3.8 or newer
3. runs `zenbook-fan check`. That one checks that the EC answers the fan protocol the way it should, and that no other program is already controlling the fan. Then it runs the fan at 30 % and then at 80 %, and checks that the EC keeps each setting and that the fan really speeds up. If anything is off, it stops before installing anything, and the EC keeps the fan.
4. installs `/usr/local/bin/zenbook-fan`, `/etc/zenbook-fan.conf` (it keeps yours on a reinstall) and `zenbook-fan.service`, and starts the service, also at every boot

If you use [asus-fan-control-ec](https://github.com/Keyitdev/asus-fan-control-ec)'s curve service, the installer stops it for the check and disables it once zenbook-fan runs, since both drive the same fan. If the install fails, it's started again.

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
zenbook-fan curve             # the fan curve (see below to change it)
journalctl -u zenbook-fan     # each speed change is logged
```

## Change the fan curve

The curve maps the CPU temperature to a fan speed, with straight lines between the points. Changes apply right away, so there's no need to restart anything.

**See the curve** (works without sudo):

```sh
zenbook-fan curve
```

```
     °C   fan
     50    0 %
   55.7   10 %  ██
   64.3   30 %  ████████
   69.9   52 %  █████████████
     80   80 %  ████████████████████
     90   92 %  ███████████████████████
     95   96 %  ████████████████████████
    100  100 %  █████████████████████████

now 42 °C -> 0 %
presets: balanced (default) <- now, quiet, cool
```

**Pick a preset:**

```sh
sudo zenbook-fan curve preset quiet      # fan off until 55 °C, ramps up slowly
sudo zenbook-fan curve preset balanced   # the default
sudo zenbook-fan curve preset cool       # starts at 40 °C, full speed at 85 °C
```

| preset | curve (°C:%) |
|---|---|
| balanced | 50:0 55.7:10 64.3:30 69.9:52 80:80 90:92 95:96 100:100 |
| quiet | 55:0 62:15 70:35 78:55 85:75 92:100 |
| cool | 40:0 45:20 55:40 65:60 75:85 85:100 |

**Set your own** as `temperature:percent` points, at least two. The fan stays at the first point's speed below it and at the last point's speed above it:

```sh
sudo zenbook-fan curve set 50:0 60:25 70:50 80:80 90:100
```

**Go back to the default:**

```sh
sudo zenbook-fan curve reset
```

**Change everything else too:** this opens `/etc/zenbook-fan.conf` in your editor. Bad values are caught before anything is saved.

```sh
sudo zenbook-fan curve edit
```

```ini
curve = 50:0 55.7:10 64.3:30 69.9:52 80:80 90:92 95:96 100:100
min_change = 15       # %, smaller changes are skipped (except to 0 or 100 %)        0-100
down_temp_drop = 6    # °C the CPU must cool before the fan slows down ...          0-50
down_delay = 30       # ... and for how many seconds                                 0-600
panic_temp = 95       # °C, full speed at or above this, whatever the curve says     50-110
interval = 1          # seconds between checks                                       0.5-10
sensor = auto         # the CPU package temperature (Intel or AMD), or the full path of a *_input file
```

Values outside those ranges are refused, so a typo can't switch off the fan control or the 95 °C safety.

If you edit the file some other way, apply it with `sudo systemctl reload zenbook-fan`.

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
- It's only x86_64 and only systemd. It won't touch the I/O ports on a machine that isn't an ASUS.
- The service runs with one capability, raw I/O port access, and no network.
- If the service can't start (a broken config, or no temperature sensor yet), the EC keeps the fan. The service tries again every 5 s, and `journalctl -u zenbook-fan` says why.
- Using a GPU-heavy load? The curve follows the CPU temperature. On the UX533FN the CPU and the MX150 share the heatsink, so that's usually enough.

## Tests

The fan-speed logic, the config handling and the EC protocol (against a simulated EC) have tests that need no hardware:

```sh
python3 -m unittest discover tests
```

## Credits

- The EC fan protocol was found and documented by Keyitdev in [asus-fan-control-ec](https://github.com/Keyitdev/asus-fan-control-ec).
- Set up by [SailorMaya](https://github.com/SailorMaya), written together with [Claude](https://claude.com/claude-code) (Anthropic).

## License

[MIT](LICENSE)
