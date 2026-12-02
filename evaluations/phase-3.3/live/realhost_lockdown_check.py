"""OPT-IN integration test of the REAL lockdown (GPT review round 1 of 02d8f35, finding 3). Not run in CI.

    AQD_H5_REAL_LOCKDOWN=1 python3 -m unittest realhost_lockdown_check -v      (as root, or with passwordless sudo)

It changes the host: it creates two disposable OS users with random names (prefix "h5lockt", never "aqd-"), with
setup-host.sh's own `useradd` flags and `passwd -l`, starts a long-running process as one of them, runs the real
task_pack.lockdown and verify_locked (real sudo, usermod, pkill, getent and pgrep; no FakeHost), and always deletes
both users and their processes afterwards. Skipped unless AQD_H5_REAL_LOCKDOWN=1 and root or passwordless sudo.
The file name does not match test_*.py on purpose: the CI job that discovers live/test_*.py refuses any skip.
"""
import os
import secrets
import subprocess
import sys
import unittest

LIVE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, LIVE)
import task_pack as tp  # noqa: E402

# setup-host.sh: useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --user-group
USERADD = ["useradd", "--system", "--no-create-home", "--home-dir", "/nonexistent", "--shell", "/usr/sbin/nologin",
           "--user-group"]


def sudo(*argv, check=True):
    return subprocess.run(["sudo", "-n", *argv], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          check=check)


def enabled():
    if os.environ.get("AQD_H5_REAL_LOCKDOWN") != "1":
        return False
    return subprocess.run(["sudo", "-n", "true"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


@unittest.skipUnless(enabled(), "opt-in: set AQD_H5_REAL_LOCKDOWN=1, as root or with passwordless sudo")
class RealLockdownTests(unittest.TestCase):
    def setUp(self):
        self.users = []
        self.procs = []
        self.addCleanup(self.cleanup)

    def make_user(self):
        name = "h5lockt" + secrets.token_hex(4)
        self.assertFalse(name.startswith("aqd"))
        self.assertNotEqual(subprocess.run(["getent", "passwd", name], stdout=subprocess.DEVNULL).returncode, 0)
        sudo(*USERADD, name)
        self.users.append(name)
        sudo("passwd", "-l", name)
        return name

    def cleanup(self):
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)
        for name in self.users:
            sudo("pkill", "-KILL", "-u", name, check=False)
            sudo("userdel", name, check=False)
            sudo("groupdel", name, check=False)  # in case userdel left the user group
        for name in self.users:
            assert subprocess.run(["getent", "passwd", name], stdout=subprocess.DEVNULL).returncode != 0, name

    def test_the_real_lockdown(self):
        target, fresh = self.make_user(), self.make_user()
        print(f"\n  users: {target} (locked down here), {fresh} (set up only)")
        for name in (target, fresh):
            status = sudo("passwd", "-S", name).stdout.split()
            print(f"  after setup, passwd -S {name}: {' '.join(status[:2])}")
            self.assertEqual(status[1], "L")  # setup already reports L: why the gate checks the expiry
        proc = subprocess.Popen(["sudo", "-n", "-u", target, "sleep", "600"], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        self.procs.append(proc)
        for _ in range(50):
            if subprocess.run(["pgrep", "-u", target], stdout=subprocess.DEVNULL).returncode == 0:
                break
            subprocess.run(["sleep", "0.1"])
        self.assertEqual(subprocess.run(["pgrep", "-u", target], stdout=subprocess.DEVNULL).returncode, 0,
                         "the long-running process did not start")
        print(f"  before: {target} runs a process; shadow {sudo('getent', 'shadow', target).stdout.strip()}")
        with self.assertRaises(tp.PackError):
            tp.verify_locked([target])  # locked by setup, not locked down
        tp.lockdown([target])           # real usermod -L -e 1, pkill -KILL, then verify_locked
        proc.wait(timeout=10)
        shadow = sudo("getent", "shadow", target).stdout.strip()
        fields = shadow.split(":")
        print(f"  after lockdown: shadow {shadow}; pgrep exit "
              f"{subprocess.run(['pgrep', '-u', target], stdout=subprocess.DEVNULL).returncode}")
        self.assertTrue(fields[1].startswith("!"))
        self.assertEqual(fields[7], "1")
        self.assertEqual(subprocess.run(["pgrep", "-u", target], stdout=subprocess.DEVNULL).returncode, 1)
        tp.verify_locked([target])
        with self.assertRaises(tp.PackError) as ctx:
            tp.verify_locked([fresh])
        print(f"  verify_locked on {fresh} (set up only): refused: {ctx.exception}")
        self.assertIn("not locked and expired", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
