"""Tests for zenbook-fan that need no hardware.  Run:  python3 -m unittest discover tests"""

import contextlib
import importlib.util
import io
import os
import random
import tempfile
import unittest
from importlib.machinery import SourceFileLoader

HERE = os.path.dirname(os.path.abspath(__file__))
_loader = SourceFileLoader("zf", os.path.join(HERE, "..", "zenbook-fan"))
_spec = importlib.util.spec_from_loader("zf", _loader)
zf = importlib.util.module_from_spec(_spec)
_loader.exec_module(zf)


def cfg(**over):
    c = {
        "curve": zf.parse_curve(zf.DEFAULTS["curve"]),
        "min_change": 15.0, "down_temp_drop": 6.0, "down_delay": 30.0,
        "panic_temp": 95.0, "interval": 1.0, "sensor": "auto",
    }
    c.update(over)
    return c


class Sim:
    """Drives a Controller like the daemon does, one second per step."""

    def __init__(self, **over):
        self.c = zf.Controller(cfg(**over))
        self.now = 0.0
        self.changes = []

    def at(self, t, seconds=1):
        for _ in range(seconds):
            new = self.c.step(t, self.now)
            if new is not None:
                self.c.applied_ok(new, t)
                self.changes.append((self.now, t, new))
            self.now += 1
        return self.c.applied


# ------------------------------------------------------------------ curve parsing

class TestParseCurve(unittest.TestCase):
    def test_basic_and_sorting(self):
        self.assertEqual(zf.parse_curve("60:30 50:0"), [(50, 0), (60, 30)])

    def test_commas_and_spaces(self):
        self.assertEqual(zf.parse_curve("40:20, 60:50,80:100"), [(40, 20), (60, 50), (80, 100)])

    def test_decimals(self):
        self.assertEqual(zf.parse_curve("55.7:10 64.3:30.5"), [(55.7, 10), (64.3, 30.5)])

    def test_bad(self):
        for bad in ["", "50:0", "50", "50:0 60", "50:0 60:abc", "50:0 60:101", "50:0 60:-1",
                    "50:0 50:20", "50:0 120:100", "-5:0 60:10", "50:0:1 60:10", "a:b c:d"]:
            with self.subTest(bad=bad), self.assertRaises(zf.ConfigError):
                zf.parse_curve(bad)

    def test_presets_parse(self):
        for name, c in zf.PRESETS.items():
            with self.subTest(name):
                pts = zf.parse_curve(c)
                self.assertEqual(pts[-1][1], 100, "every preset should reach full speed")

    def test_format_roundtrip(self):
        for c in list(zf.PRESETS.values()) + ["40:20 60:50.5 80:100"]:
            pts = zf.parse_curve(c)
            self.assertEqual(zf.parse_curve(zf.format_curve(pts)), pts)


class TestCurveAt(unittest.TestCase):
    pts = [(50, 0), (60, 20), (80, 100)]

    def test_points_and_between(self):
        self.assertEqual(zf.curve_at(self.pts, 50), 0)
        self.assertEqual(zf.curve_at(self.pts, 55), 10)
        self.assertEqual(zf.curve_at(self.pts, 60), 20)
        self.assertEqual(zf.curve_at(self.pts, 70), 60)
        self.assertEqual(zf.curve_at(self.pts, 80), 100)

    def test_flat_outside(self):
        self.assertEqual(zf.curve_at(self.pts, -10), 0)
        self.assertEqual(zf.curve_at(self.pts, 200), 100)
        self.assertEqual(zf.curve_at([(40, 20), (90, 100)], 30), 20)

    def test_monotonic_default(self):
        pts = zf.parse_curve(zf.DEFAULTS["curve"])
        prev = -1
        for i in range(0, 1200):
            v = zf.curve_at(pts, i / 10)
            self.assertGreaterEqual(v, prev)
            self.assertTrue(0 <= v <= 100)
            prev = v


# ------------------------------------------------------------------ config file

class TestConfig(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "zenbook-fan.conf")
        self._old = zf.CONFIG
        zf.CONFIG = self.path

    def tearDown(self):
        zf.CONFIG = self._old
        self.dir.cleanup()

    def write(self, text):
        with open(self.path, "w") as f:
            f.write(text)

    def test_missing_file_gives_defaults(self):
        c = zf.load_config(self.path)
        self.assertEqual(c["curve"], zf.parse_curve(zf.DEFAULTS["curve"]))
        self.assertEqual(c["min_change"], 15)

    def test_shipped_config_matches_defaults(self):
        c = zf.load_config(os.path.join(HERE, "..", "zenbook-fan.conf"))
        d = zf.load_config(self.path)  # missing -> defaults
        self.assertEqual(c, d)

    def test_comments_and_spaces(self):
        self.write("# hi\n\n  min_change=10   # inline\ncurve = 40:0 80:100\n")
        c = zf.load_config(self.path)
        self.assertEqual(c["min_change"], 10)
        self.assertEqual(c["curve"], [(40, 0), (80, 100)])

    def test_errors(self):
        for text in ["nonsense\n", "foo = 1\n", "min_change = lots\n", "curve = 50:0\n"]:
            self.write(text)
            with self.subTest(text=text), self.assertRaises(zf.ConfigError):
                zf.load_config(self.path)

    def test_number_ranges(self):
        for line in ["interval = inf", "interval = nan", "panic_temp = nan",
                     "panic_temp = 200", "panic_temp = 20", "min_change = -5", "min_change = nan",
                     "min_change = 101", "down_delay = -1", "down_delay = 1e9", "down_temp_drop = -inf"]:
            self.write(line + "\n")
            with self.subTest(line=line), self.assertRaises(zf.ConfigError):
                zf.load_config(self.path, strict=True)
        for line in ["interval = 0.5", "interval = 10", "panic_temp = 110", "min_change = 0",
                     "down_delay = 0", "down_temp_drop = 0"]:
            self.write(line + "\n")
            with self.subTest(line=line):
                zf.load_config(self.path)

    def test_old_values_are_clamped(self):
        # older versions accepted these, so an upgrade must not refuse them
        for line, want in [("interval = 0.2", 0.5), ("interval = 0.01", 0.5), ("interval = 1000", 10),
                           ("down_delay = 900", 600), ("min_change = -5", 0), ("panic_temp = 200", 110)]:
            self.write(line + "\n")
            with self.subTest(line=line):
                self.assertEqual(zf.load_config(self.path)[line.split()[0]], want)

    def test_sensor_setting(self):
        self.write("sensor = sys/class/hwmon/hwmon6/temp1_input\n")   # older versions read it from /
        self.assertEqual(zf.load_config(self.path)["sensor"], "/sys/class/hwmon/hwmon6/temp1_input")
        with self.assertRaises(zf.ConfigError):                  # but not in a new edit
            zf.write_config("sensor = sys/class/hwmon/hwmon6/temp1_input\n")
        with self.assertRaises(zf.ConfigError):        # absolute, but nothing to read
            zf.write_config("sensor = /nonexistent/temp1_input\n")
        temp = os.path.join(self.dir.name, "temp1_input")
        with open(temp, "w") as f:
            f.write("45000\n")
        zf.write_config(f"sensor = {temp}\n")
        self.assertEqual(zf.load_config(self.path)["sensor"], temp)

    def test_save_curve_keeps_the_rest(self):
        original = open(os.path.join(HERE, "..", "zenbook-fan.conf")).read()
        self.write(original)
        zf.save_curve(zf.parse_curve("40:10 90:100"))
        after = open(self.path).read()
        self.assertEqual(zf.load_config(self.path)["curve"], [(40, 10), (90, 100)])
        self.assertEqual(len(after.splitlines()), len(original.splitlines()))
        changed = [(a, b) for a, b in zip(original.splitlines(), after.splitlines()) if a != b]
        self.assertEqual(len(changed), 1)
        self.assertTrue(changed[0][1].startswith("curve = "))

    def test_save_curve_ignores_commented_line(self):
        self.write("# curve = 1:1 2:2\nmin_change = 10\n")
        zf.save_curve(zf.parse_curve("40:10 90:100"))
        text = open(self.path).read()
        self.assertIn("# curve = 1:1 2:2", text)
        self.assertEqual(zf.load_config(self.path)["curve"], [(40, 10), (90, 100)])
        self.assertEqual(zf.load_config(self.path)["min_change"], 10)

    def test_save_curve_no_trailing_newline(self):
        self.write("min_change = 10\nsensor = auto")      # no newline at the end, no curve line
        zf.save_curve(zf.parse_curve("40:10 90:100"))
        c = zf.load_config(self.path)
        self.assertEqual(c["sensor"], "auto")
        self.assertEqual(c["curve"], [(40, 10), (90, 100)])
        self.assertEqual(c["min_change"], 10)

    def test_save_curve_creates_file(self):
        zf.save_curve(zf.parse_curve("40:10 90:100"))
        self.assertEqual(zf.load_config(self.path)["curve"], [(40, 10), (90, 100)])

    def test_concurrent_saves(self):
        import threading
        self.write(open(os.path.join(HERE, "..", "zenbook-fan.conf")).read())
        errors = []

        def go(i):
            try:
                zf.save_curve(zf.parse_curve(f"40:{i} 90:100"))
            except Exception as e:  # noqa
                errors.append(e)
        threads = [threading.Thread(target=go, args=(i,)) for i in range(30)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        c = zf.load_config(self.path)                 # still valid, one of the 30
        self.assertEqual(c["curve"][1], (90, 100))
        self.assertEqual(sorted(os.listdir(self.dir.name)), ["zenbook-fan.conf", "zenbook-fan.conf.lock"])

    def test_bad_write_leaves_file_alone(self):
        self.write("min_change = 10\n")
        with self.assertRaises(zf.ConfigError) as e:
            zf.write_config("min_change = ten\n")
        self.assertNotIn(".zenbook-fan-", str(e.exception))
        self.assertEqual(open(self.path).read(), "min_change = 10\n")
        self.assertEqual(os.listdir(self.dir.name), ["zenbook-fan.conf"])


# ------------------------------------------------------------------ the speed logic

class TestController(unittest.TestCase):
    def test_first_step_applies_curve(self):
        self.assertEqual(Sim().at(40), 0)
        self.assertEqual(Sim().at(70), 52)

    def test_speeds_up_at_once(self):
        s = Sim()
        s.at(45)
        self.assertEqual(s.at(70), 52)

    def test_small_increase_skipped(self):
        s = Sim()
        self.assertEqual(s.at(65), 33)   # 32.75 %
        self.assertEqual(s.at(67), 33)   # curve 41 %: +8, skipped
        self.assertEqual(s.at(69), 48)   # curve 48.5 %: +15, applied

    def test_never_more_than_min_change_below_curve(self):
        s = Sim()
        for t in [40 + i * 0.3 for i in range(200)]:
            s.at(t)
            self.assertLess(s.c.target - s.c.applied, 15)

    def test_full_speed_bypasses_min_change(self):
        s = Sim(curve=zf.parse_curve("50:0 80:90 90:100"))
        s.at(80)                    # 90 %
        self.assertEqual(s.at(90), 100)  # +10 but to 100: allowed

    def test_panic(self):
        s = Sim()
        s.at(60)
        self.assertEqual(s.at(95), 100)   # curve says 96, panic says 100
        s = Sim(curve=zf.parse_curve("50:0 100:50"))
        s.at(90)
        self.assertEqual(s.at(96), 100)

    def test_slows_down_only_after_drop_and_delay(self):
        s = Sim()
        s.at(80)                         # 80 % at 80 °C
        self.assertEqual(s.at(76, 120), 80)  # only 4 °C cooler: never slows down
        self.assertEqual(s.at(74, 29), 80)   # 6 °C cooler, 29 s: not yet
        self.assertEqual(s.at(74, 2), 63)    # 30 s: down to the curve (63.4 %)

    def test_delay_restarts_if_it_warms_up(self):
        s = Sim()
        s.at(80)
        s.at(70, 20)
        s.at(78, 1)          # back up: the timer starts over
        self.assertEqual(s.at(70, 29), 80)
        self.assertEqual(s.at(70, 2), 52)   # 52.3 %

    def test_small_decrease_skipped_but_zero_allowed(self):
        s = Sim()
        s.at(58)                  # 15 %
        self.assertEqual(s.c.applied, 15)
        self.assertEqual(s.at(52, 60), 15)   # curve 4 %: -11, and > 0: stays
        self.assertEqual(s.at(50, 31), 0)    # curve 0 %: always allowed

    def test_reset_applies_immediately(self):
        s = Sim()
        s.at(80)
        s.c.reset(cfg(curve=zf.parse_curve("50:0 100:20")))
        self.assertEqual(s.at(80), 12)

    def test_no_hunting_on_noisy_steady_load(self):
        rnd = random.Random(1)
        s = Sim()
        s.at(66)
        for _ in range(3600):
            s.at(66 + rnd.uniform(-3, 3))
        self.assertLessEqual(len(s.changes), 3, s.changes)

    def test_random_walk_invariants(self):
        for seed in range(20):
            rnd = random.Random(seed)
            s = Sim()
            t = 45.0
            for _ in range(20000):
                t = min(105, max(30, t + rnd.gauss(0, 1.2)))
                before = s.c.applied
                after = s.at(t)
                self.assertTrue(0 <= after <= 100)
                self.assertLess(s.c.target - after, 15)          # never far below the curve
                if t >= 95:
                    self.assertEqual(after, 100)                  # panic
                if before is not None and after < before:
                    # it only slows down after a 6 °C drop held for 30 s
                    self.assertLessEqual(t, s.changes[-2][1] - 6)


# ------------------------------------------------------------------ the EC protocol, on a fake EC

class FakeEC:
    """Speaks the EC side of the 0x25C/0x25D protocol."""

    def __init__(self, fans=2):
        self.regs = {0x30: fans, 0x31: 0, 0x32: 0}
        self.duty = [0] * fans
        self.rpm = [0] * fans
        self.out = []          # bytes waiting for the host
        self.buf = None        # command in progress
        self.log = []          # (reg, value) writes, in order
        self.busy = 0          # report IBF this many more times

    def status(self):
        st = 0
        if self.out:
            st |= zf.OBF
        if self.busy:
            self.busy -= 1
            st |= zf.IBF
        return st

    def read_data(self):
        return self.out.pop(0) if self.out else 0

    def write_cmd(self, b):
        if b == zf.PREAMBLE:
            self.buf = []
        else:
            self.buf = [b]
        self.busy = 2

    def write_data(self, b):
        self.buf.append(b)
        self.busy = 1
        if self.buf[0] == zf.CMD_VERSION and len(self.buf) == 2:
            self.out.append(2)
        if self.buf[0] == zf.CMD_TABLE and len(self.buf) == 4:
            _, sel, reg, val = self.buf
            fan = self.regs[0x32]
            if sel == zf.TBL_WRITE:
                self.log.append((reg, val))
                if reg == 0x35:
                    self.duty[fan] = val
                else:
                    self.regs[reg] = val
            elif sel == zf.TBL_READ:
                if reg in (0x33, 0x34, 0x35) and fan < len(self.duty):
                    v = {0x35: self.duty[fan], 0x33: self.rpm[fan] & 0xFF,
                         0x34: self.rpm[fan] >> 8}[reg]
                else:
                    v = self.regs.get(reg, 0)
                self.out.append(v)


def fake_ec(fake):
    ec = zf.EC.__new__(zf.EC)
    ec._count = None

    def _in(port):
        return fake.status() if port == zf.CMD_PORT else fake.read_data()

    def _out(port, val):
        (fake.write_cmd if port == zf.CMD_PORT else fake.write_data)(val)
    ec._in, ec._out = _in, _out
    return ec


class TestECProtocol(unittest.TestCase):
    def setUp(self):
        self._sleep = zf.time.sleep
        zf.time.sleep = lambda s: None

    def tearDown(self):
        zf.time.sleep = self._sleep

    def test_set_duty_order(self):
        f = FakeEC()
        fake_ec(f).set_duty(138)
        # per fan: select, manual mode, select again, duty
        self.assertEqual(f.log, [(0x32, 0), (0x31, 1), (0x32, 0), (0x35, 138),
                                 (0x32, 1), (0x31, 1), (0x32, 1), (0x35, 138)])
        self.assertEqual(f.duty, [138, 138])
        self.assertEqual(f.regs[0x31], 1)

    def test_release_and_read(self):
        f = FakeEC()
        ec = fake_ec(f)
        ec.set_duty(200)
        f.rpm = [0, 4637]
        fans, mode = ec.fans()
        self.assertEqual(mode, 1)
        self.assertEqual(fans, [(200, 0), (200, 4637)])
        self.assertTrue(ec.release())
        self.assertEqual(f.regs[0x31], 0)

    def test_version(self):
        self.assertEqual(fake_ec(FakeEC()).version(), 2)

    def test_unknown_fan_count_refused(self):
        for n in (0, 3, 255):
            with self.subTest(n=n), self.assertRaises(zf.ECError):
                fake_ec(FakeEC(fans=n)).fan_count()

    def test_one_fan(self):
        f = FakeEC(fans=1)
        fake_ec(f).set_duty(50)
        self.assertEqual(f.duty, [50])

    def test_stale_output_drained(self):
        f = FakeEC()
        f.out = [0xAA, 0xBB]          # junk left from someone else
        self.assertEqual(fake_ec(f).read(0x30), 2)

    def test_timeout(self):
        f = FakeEC()
        f.status = lambda: zf.IBF     # stuck busy
        with self.assertRaises(zf.ECError):
            fake_ec(f).read(0x30)

    def test_set_and_verify(self):
        f = FakeEC()
        self.assertIsNone(zf.set_and_verify(fake_ec(f), 30))
        self.assertEqual(f.duty, [zf.pct_to_duty(30)] * 2)

    def test_set_and_verify_catches_ignored_writes(self):
        f = FakeEC()
        real = f.write_data

        def ignore_duty(b):            # an EC that doesn't keep what we write to 0x35
            real(b)
            if f.log and f.log[-1][0] == 0x35:
                f.duty = [0] * len(f.duty)
        f.write_data = ignore_duty
        self.assertIn("didn't keep the duty", zf.set_and_verify(fake_ec(f), 30))

    def test_set_and_verify_catches_no_manual_mode(self):
        f = FakeEC()
        real = f.write_data

        def ignore_mode(b):
            real(b)
            f.regs[0x31] = 0
        f.write_data = ignore_mode
        self.assertIn("manual mode", zf.set_and_verify(fake_ec(f), 30))

    def test_tach_ignores_impossible_values(self):
        f = FakeEC()
        f.rpm = [0xFFFF, 3000]
        self.assertEqual(zf.tach(fake_ec(f)), 3000)
        f.rpm = [0xFFFF, 0xFFFF]
        self.assertEqual(zf.tach(fake_ec(f)), 0)

    def test_percent_duty(self):
        self.assertEqual(zf.pct_to_duty(0), 0)
        self.assertEqual(zf.pct_to_duty(100), 255)
        self.assertEqual(zf.pct_to_duty(54), 138)
        for p in range(101):
            self.assertEqual(zf.duty_to_pct(zf.pct_to_duty(p)), p)


class TestGuards(unittest.TestCase):
    def test_no_port_io_off_asus(self):
        old = zf.model
        zf.model = lambda: ("Dell Inc.", "XPS")
        try:
            with self.assertRaises(SystemExit):
                zf.EC()
        finally:
            zf.model = old

    def test_auto_releases_even_when_locked(self):
        d = tempfile.TemporaryDirectory()
        old = (zf.LOCK, zf.service_active, zf.EC)
        zf.LOCK = os.path.join(d.name, "lock")
        zf.service_active = lambda: False
        touched = []
        class FakeEC:
            def release(self):
                touched.append(1)
                return True
        zf.EC = FakeEC
        try:
            held = zf.lock()          # another zenbook-fan holds it
            self.assertIsNotNone(held)
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(zf.cmd_auto(), 0)
            self.assertIn("anyway", err.getvalue())
            self.assertEqual(touched, [1])
        finally:
            zf.LOCK, zf.service_active, zf.EC = old
            held.close()
            d.cleanup()

    def test_check_release_is_not_cut_short_by_signals(self):
        import signal
        seen = []
        class FakeEC:
            def version(self): return 1
            def fan_count(self): return 1
            def read(self, reg): return 0
            def release(self):
                seen.append([signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)])
                return True
        names = ("model", "need_exclusive", "EC", "set_and_verify", "settled_rpm", "tach")
        old = {n: getattr(zf, n) for n in names}
        old_sleep, old_handlers = zf.time.sleep, {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
        zf.model = lambda: ("ASUSTeK COMPUTER INC.", "UX533FN")
        zf.need_exclusive = lambda: None
        zf.EC = FakeEC
        zf.set_and_verify = lambda ec, pct: None
        zf.settled_rpm = lambda ec: 2000
        zf.tach = lambda ec: 4000
        zf.time.sleep = lambda _: None
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(zf.cmd_check(), 0)
            self.assertEqual(seen, [[signal.SIG_IGN] * 3])
            self.assertNotEqual(signal.getsignal(signal.SIGINT), signal.SIG_IGN)   # restored after
        finally:
            for n, v in old.items():
                setattr(zf, n, v)
            zf.time.sleep = old_sleep
            for s, h in old_handlers.items():
                signal.signal(s, h)

    def test_bad_editor_setting_gives_a_message(self):
        old = {k: os.environ.get(k) for k in ("VISUAL", "EDITOR")}
        try:
            for visual in ["vim '", "   "]:
                os.environ["VISUAL"] = visual
                with self.subTest(visual=visual), contextlib.redirect_stderr(io.StringIO()) as err, \
                        self.assertRaises(SystemExit):
                    zf.edit_config()
                self.assertIn("editor", err.getvalue())
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_set_rejects_bad_percent(self):
        for bad in ["-1", "101", "abc", "50.5"]:
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                zf.cmd_set(bad)


if __name__ == "__main__":
    unittest.main()
