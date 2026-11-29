"""Pure-python tests of the installer's logic (no Qt, no root, no network):
    python3 -m unittest discover -s linux-installer/tests
"""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hebrish_installer import core  # noqa: E402

APT = ROOT.parent / "desktop" / "packaging" / "apt"


class Components(unittest.TestCase):
    def test_list(self):
        cs = core.load_components()
        self.assertEqual([c.id for c in cs], ["hebrish", "asr-mic-tuner", "meorav"])
        self.assertEqual([c.default for c in cs], [True, True, False])
        self.assertTrue(cs[2].experimental)
        for c in cs:
            self.assertTrue(c.icon_path.is_file(), c.icon)

    def test_allow_lists_agree(self):
        ids = {c.id for c in core.load_components()}
        self.assertEqual(core.helper_allowed(), ids)
        self.assertEqual(core.setup_allowed((APT / "setup.sh").read_text()), ids)


class AptFiles(unittest.TestCase):
    def test_sources_and_key_come_from_desktop_packaging(self):
        self.assertEqual(core.apt_dir().resolve(), APT.resolve())
        info = core.repo_info()
        self.assertTrue(info["uri"].startswith("https://"))
        self.assertEqual((info["suite"], info["component"], info["arch"]), ("stable", "main", "amd64"))
        self.assertEqual(info["signed_by"], "/etc/apt/keyrings/hebrish-archive-keyring.gpg")
        self.assertEqual(core.fingerprint(), "4745D63577C81400DBB743DFDBD1F5A22CA1B27B")

    def test_parse_sources(self):
        s = core.parse_sources("# c\nTypes: deb\nURIs: https://x.example/apt/ \nSuites: stable\n\nTypes: other\n")
        self.assertEqual(s["URIs"], "https://x.example/apt/")
        self.assertNotIn("other", s.values())
        self.assertEqual(core.repo_info("URIs: https://x.example/apt/\n")["uri"], "https://x.example/apt")


class Versions(unittest.TestCase):
    def test_compare(self):
        c = core.compare_versions
        for a, b in [("1.051-1", "1.050-1"), ("1.0", "1.0~rc1"), ("1:0.1", "9.9"), ("1.10", "1.9"),
                     ("3.2", "3.1.9"), ("0.2.0-1", "0.1.0-1"), ("1.0-2", "1.0-1"), ("1.0a", "1.0")]:
            self.assertEqual(c(a, b), 1, (a, b))
            self.assertEqual(c(b, a), -1, (b, a))
        self.assertEqual(c("1.051-1", "1.051-1"), 0)
        self.assertEqual(c("1.0", "1.00"), 0)

    def test_display(self):
        self.assertEqual(core.display_version("1.051-1"), "1.051")
        self.assertEqual(core.display_version("3.2"), "3.2")
        self.assertEqual(core.display_version(None), "")

    def test_update_available(self):
        c = core.load_components()[0]
        c.installed, c.available = "1.050-1", "1.051-1"
        self.assertTrue(c.update_available)
        c.installed = "1.051-1"
        self.assertFalse(c.update_available)
        c.available = None
        self.assertFalse(c.update_available)

    def test_packages_index(self):
        text = ("Package: hebrish\nVersion: 1.049-1\n\nPackage: hebrish\nVersion: 1.051-1\n\n"
                "Package: hebrish\nVersion: 1.050-1\n\nPackage: asr-mic-tuner\nVersion: 3.2\n")
        self.assertEqual(core.parse_packages_index(text), {"hebrish": "1.051-1", "asr-mic-tuner": "3.2"})

    def test_dpkg_query(self):
        out = "hebrish\tii \t1.050-1\nmeorav\trc \t0.1.0-1\nasr-mic-tuner\tiU \t3.2\n"
        self.assertEqual(core.parse_dpkg_query(out), {"hebrish": "1.050-1", "asr-mic-tuner": "3.2"})


class System(unittest.TestCase):
    U = {"ID": "ubuntu", "VERSION_ID": "26.04", "PRETTY_NAME": "Ubuntu 26.04 LTS", "UBUNTU_CODENAME": "resolute"}

    def test_ubuntu(self):
        r = core.check_system(self.U, "amd64", True, True)
        self.assertTrue(r.ok)
        self.assertFalse(r.warning)

    def test_derivative_warns(self):
        r = core.check_system({"ID": "linuxmint", "UBUNTU_CODENAME": "resolute", "PRETTY_NAME": "Mint"},
                              "amd64", True, True)
        self.assertTrue(r.ok)
        self.assertIn("based on Ubuntu 26.04", r.warning)

    def test_blocked(self):
        self.assertFalse(core.check_system({"ID": "ubuntu", "VERSION_ID": "24.04"}, "amd64", True, True).ok)
        self.assertFalse(core.check_system(self.U, "arm64", True, True).ok)
        self.assertFalse(core.check_system({"ID": "fedora"}, None, False, True).ok)
        self.assertFalse(core.check_system(self.U, "amd64", True, False).ok)

    def test_os_release(self):
        d = core.read_os_release('ID=ubuntu\nVERSION_ID="26.04"\n# x\n')
        self.assertEqual(d, {"ID": "ubuntu", "VERSION_ID": "26.04"})


class Helper(unittest.TestCase):
    def run_helper(self, *args):
        return subprocess.run(["/bin/sh", str(core.HELPER), *args], capture_output=True, text=True)

    def test_check(self):
        r = self.run_helper("check", "install", "hebrish", "asr-mic-tuner", "remove", "meorav")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_rejects(self):
        for args in (("check", "install", "curl"), ("check", "install", "hebrish;rm"), ("check",),
                     ("check", "hebrish"), ("check", "install", "hebrish", "remove", "hebrish"),
                     ("rm", "install", "hebrish"), ("check", "install", "--purge")):
            self.assertNotEqual(self.run_helper(*args).returncode, 0, args)

    def test_apply_needs_root(self):
        import os
        if os.geteuid() == 0:
            self.skipTest("running as root")
        self.assertEqual(self.run_helper("apply", "install", "hebrish").returncode, 1)

    def test_command(self):
        cmd = core.pkexec_command(Path("/tmp/x/helper.sh"), ["hebrish"], ["meorav"])
        self.assertEqual(cmd, ["pkexec", "/bin/sh", "/tmp/x/helper.sh", "apply", "install", "hebrish",
                               "remove", "meorav"])

    def test_child_env(self):
        e = core.child_env({"APPIMAGE": "/a", "APPDIR": "/b", "PYTHONPATH": "/c", "HOME": "/h"})
        self.assertEqual(e, {"HOME": "/h"})


class ProgressAndErrors(unittest.TestCase):
    def test_progress_monotonic(self):
        p = core.Progress()
        lines = ["@@ step install hebrish", "Hit:1 https://x InRelease", "dlstatus:1:50:Retrieving",
                 "Reading package lists...", "dlstatus:1:20:Retrieving file 1",
                 "dlstatus:1:100:done", "pmstatus:hebrish:10:Preparing", "pmstatus:hebrish:90:Configuring",
                 "dlstatus:1:0:late", "@@ done"]
        seen, hidden = [], []
        for ln in lines:
            hidden.append(p.feed(ln))
            seen.append(p.value)
        self.assertEqual(seen, sorted(seen))
        self.assertEqual(seen[-1], 100)
        self.assertTrue(hidden[2] and hidden[6])
        self.assertFalse(hidden[1])

    def test_classify(self):
        self.assertEqual(core.classify(0, "").kind, "ok")
        self.assertEqual(core.classify(126, "").kind, "cancelled")
        self.assertEqual(core.classify(127, "").kind, "cancelled")
        self.assertEqual(core.classify(100, "@@ step\nE: Could not get lock /var/lib/dpkg/lock-frontend").kind, "lock")
        self.assertEqual(core.classify(6, "@@ step\ncurl: (6) Could not resolve host").kind, "network")
        self.assertEqual(core.classify(1, "@@ step\nKeyring fingerprint mismatch").retry, False)
        self.assertEqual(core.classify(1, "@@ step\nboom").kind, "failed")

    def test_json_message(self):
        out = 'warning\n{"ok": true, "state": "on", "message": "ASR Mic is on."}\n'
        self.assertEqual(core.parse_json_message(out)["message"], "ASR Mic is on.")
        self.assertIsNone(core.parse_json_message("no json"))


if __name__ == "__main__":
    unittest.main()
