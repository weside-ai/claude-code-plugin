"""install_launcher.py: install, refresh, foreign-file refusal, backup and revert."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import install_launcher as ins
import pytest


class LauncherInstallerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        home = Path(self._tmp.name)
        self._orig = (ins.BIN_DIR, ins.TARGET, ins.BACKUP)
        ins.BIN_DIR = home / ".local" / "bin"
        ins.TARGET = ins.BIN_DIR / "wclaude"
        ins.BACKUP = home / ".claude" / "we-wclaude-backup"
        self._path = os.environ.get("PATH", "")

    def tearDown(self):
        ins.BIN_DIR, ins.TARGET, ins.BACKUP = self._orig
        os.environ["PATH"] = self._path
        self._tmp.cleanup()

    def test_shipped_script_carries_the_marker(self):
        self.assertIn(ins.MARKER, ins.SOURCE.read_bytes())

    def test_apply_installs_executable_copy(self):
        self.assertEqual(ins.state(), "missing")
        self.assertEqual(ins.cmd_apply(force=False), 0)
        self.assertEqual(ins.TARGET.read_bytes(), ins.SOURCE.read_bytes())
        self.assertTrue(os.access(ins.TARGET, os.X_OK))
        self.assertEqual(ins.state(), "current")

    def test_stale_copy_is_refreshed(self):
        ins.cmd_apply(force=False)
        ins.TARGET.write_bytes(ins.SOURCE.read_bytes() + b"\n# local edit\n")
        self.assertEqual(ins.state(), "stale")
        self.assertEqual(ins.cmd_apply(force=False), 0)
        self.assertEqual(ins.state(), "current")

    def test_foreign_file_refused_without_force(self):
        ins.BIN_DIR.mkdir(parents=True)
        ins.TARGET.write_text("#!/bin/sh\necho mine\n")
        self.assertEqual(ins.state(), "foreign")
        self.assertEqual(ins.cmd_apply(force=False), 1)
        self.assertEqual(ins.TARGET.read_text(), "#!/bin/sh\necho mine\n")

    def test_force_backs_up_and_revert_restores(self):
        ins.BIN_DIR.mkdir(parents=True)
        ins.TARGET.write_text("#!/bin/sh\necho mine\n")
        self.assertEqual(ins.cmd_apply(force=True), 0)
        self.assertEqual(ins.state(), "current")
        self.assertEqual(ins.BACKUP.read_text(), "#!/bin/sh\necho mine\n")
        self.assertEqual(ins.cmd_revert(), 0)
        self.assertEqual(ins.TARGET.read_text(), "#!/bin/sh\necho mine\n")
        self.assertFalse(ins.BACKUP.exists())

    def test_revert_removes_ours_and_leaves_foreign(self):
        ins.cmd_apply(force=False)
        self.assertEqual(ins.cmd_revert(), 0)
        self.assertFalse(ins.TARGET.exists())
        ins.BIN_DIR.mkdir(parents=True, exist_ok=True)
        ins.TARGET.write_text("foreign")
        self.assertEqual(ins.cmd_revert(), 0)
        self.assertEqual(ins.TARGET.read_text(), "foreign")

    def test_on_path(self):
        ins.BIN_DIR.mkdir(parents=True)
        os.environ["PATH"] = os.pathsep.join(["/usr/bin", str(ins.BIN_DIR)])
        self.assertTrue(ins.on_path())
        os.environ["PATH"] = "/usr/bin"
        self.assertFalse(ins.on_path())

    def test_apply_installs_we_worker_next_to_wclaude_and_revert_removes_it(self):
        worker = ins.tools()[1]
        self.assertIn(ins.WORKER_MARKER, ins.WORKER_SOURCE.read_bytes())
        self.assertEqual(ins.cmd_apply(force=False), 0)
        self.assertEqual(worker[0], ins.BIN_DIR / "we-worker")
        self.assertEqual(worker[0].read_bytes(), ins.WORKER_SOURCE.read_bytes())
        self.assertTrue(os.access(worker[0], os.X_OK))
        self.assertEqual(ins.cmd_revert(), 0)
        self.assertFalse(worker[0].exists())

    def test_a_foreign_we_worker_is_refused_and_wclaude_still_installs(self):
        ins.BIN_DIR.mkdir(parents=True)
        (ins.BIN_DIR / "we-worker").write_text("#!/bin/sh\necho host\n")
        self.assertEqual(ins.cmd_apply(force=False), 1)
        self.assertEqual(ins.state(), "current")
        self.assertEqual((ins.BIN_DIR / "we-worker").read_text(), "#!/bin/sh\necho host\n")

    def test_status_names_a_missing_we_worker_even_when_wclaude_is_current(self):
        ins.copy_script()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ins.cmd_status()
        self.assertIn("VERDICT: " + ins.VERDICT_ACTIVE, out.getvalue())
        self.assertIn("NOTE: " + ins.WORKER_NOTE_APPLY + " (missing)", out.getvalue())

    def test_the_collector_comes_only_by_its_own_flag(self):
        collector = ins.collector_tool()
        self.assertIn(ins.COLLECTOR_MARKER, ins.COLLECTOR_SOURCE.read_bytes())
        self.assertEqual(ins.cmd_apply(force=False), 0)
        self.assertFalse(collector[0].exists())
        self.assertEqual(ins.cmd_revert(), 0)
        self.assertEqual(ins.cmd_apply(force=False, collector=True), 0)
        self.assertTrue(os.access(collector[0], os.X_OK))
        self.assertEqual([p.name for p in ins.BIN_DIR.iterdir()], ["we-crew-collector"])
        collector[0].write_bytes(ins.COLLECTOR_SOURCE.read_bytes() + b"# older\n")
        self.assertEqual(ins.cmd_apply(force=False), 0)  # refreshed where it is
        self.assertEqual(ins.state(collector), "current")
        self.assertEqual(ins.cmd_revert(), 0)  # a registered service still starts it
        self.assertTrue(collector[0].exists())
        self.assertEqual(ins.cmd_revert(collector=True), 0)
        self.assertFalse(collector[0].exists())


PLUGIN = Path(__file__).resolve().parents[1]


class Machine:
    """A home with a crew that names circle 5 and `we` installed in one version."""

    def __init__(self, tmp):
        self.tmp, self.home, self.crew = tmp, tmp / "home", tmp / "crew"
        self.state, self.bin = tmp / "state", tmp / "bin"
        for folder in (self.home / ".claude" / "plugins", self.crew / ".weside", self.bin):
            folder.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.crew)], check=True)
        (self.crew / ".weside" / "config.json").write_text('{"weside": {"circle_id": 5}}')
        crew = {"version": 2, "roles": {"coordinator": "ada"}, "members": {"ada": {"name": "Ada"}}}
        (self.crew / ".weside" / "crew.json").write_text(json.dumps(crew))
        # a module of the crew's repo is no part of the program
        (self.crew / "json.py").write_text("raise SystemExit('the repo ran')")
        (self.bin / "python3").symlink_to(sys.executable)
        self.installed = self.home / ".claude" / "plugins" / "installed_plugins.json"

    def install(self, version):
        root = self.tmp / "plugins" / version
        (root / ".claude-plugin").mkdir(parents=True)
        (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": version}))
        for part in ("scripts", "hooks"):
            (root / part).symlink_to(PLUGIN / part)
        entry = {"scope": "user", "installPath": str(root), "version": version}
        new = self.installed.with_suffix(".new")
        new.write_text(json.dumps({"plugins": {"we@weside-ai": [entry]}}))
        os.replace(new, self.installed)
        return root

    def start(self):
        """As the service starts it: the crew's folder as its one argument, a bare environment."""
        return subprocess.Popen(
            [str(ins.COLLECTOR_SOURCE), str(self.crew)],
            env={
                "HOME": str(self.home),
                "PATH": f"{self.bin}:/usr/bin:/bin",
                "LANG": "C.UTF-8",
                "WE_STATE_DIR": str(self.state),
            },
            cwd="/",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )


@pytest.mark.parametrize("version", [None, "9.99.0", "8.120.3", "gone", "9.99.1"])
def test_the_collector_refuses_a_missing_or_outdated_plugin(tmp_path, version):
    """78 is the service's word for it. The oldest version that is allowed gets past the check:
    this stand-in then ends on the program it does not have."""
    machine = Machine(tmp_path)
    if version:
        root = machine.install("9.99.0" if version == "gone" else version)
        for part in ("scripts", "hooks"):
            (root / part).unlink()
        if version == "gone":
            (root / ".claude-plugin" / "plugin.json").unlink()
    proc = machine.start()
    err = proc.communicate(timeout=30)[1]
    assert (proc.returncode == 78) == (version != "9.99.1"), err
    assert "the repo ran" not in err
    assert not (machine.state / "crew").exists()


def test_after_an_update_the_next_start_runs_the_new_version(tmp_path):
    """The real script and the real loop: it ends with 0 at the change, the id stays."""
    machine = Machine(tmp_path)
    document, ids = machine.state / "crew" / "5.json", []
    procs = []

    def runs(root):
        procs.append(machine.start())
        began, end = time.time(), time.monotonic() + 40
        while not (document.is_file() and document.stat().st_mtime >= began - 1):
            assert procs[-1].poll() is None, procs[-1].stderr.read()
            assert time.monotonic() < end, "no document"
            time.sleep(0.1)
        shown = subprocess.run(
            ["ps", "-ww", "-o", "command=", "-p", str(procs[-1].pid)],
            capture_output=True,
            text=True,
            check=True,
        )
        assert str(root / "scripts") in shown.stdout
        ids.append(json.loads(document.read_text())["document_id"])

    try:
        runs(machine.install("9.200.0"))
        new = machine.install("9.201.0")
        assert procs[0].wait(40) == 0
        document.unlink()
        runs(new)
        assert ids[0] == ids[1]
    finally:
        for proc in procs:
            proc.kill()
            proc.wait()
            proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
