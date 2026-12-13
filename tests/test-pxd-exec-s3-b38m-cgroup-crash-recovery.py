#!/usr/bin/env python3
"""Disposable B38-M cgroup v2 stop recovery, never a provider or live service.

Real kernel test is opt-in, confined to a uniquely named delegated CI unit.
The cooperating fixture cannot certify hostile workloads or real authority.
"""
import argparse
from contextlib import closing, contextmanager
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve()
PYTHON = "/usr/bin/python3"
CGROOT = Path("/sys/fs/cgroup")
TIMEOUT = 8
NONCE = re.compile(r"[0-9a-f]{32}")
UNIT = re.compile(r"b38m-fixture-[0-9]+-[0-9]+\.service")
ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
       "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"}

class Refused(RuntimeError):
    pass

def deny(code):
    raise Refused("B38M_REFUSED_" + code)

def self_cgroup():
    lines = Path("/proc/self/cgroup").read_text().splitlines()
    matches = [line[3:] for line in lines if line.startswith("0::")]
    if len(matches) != 1 or not matches[0].startswith("/"):
        deny("CGROUP_V2_REQUIRED")
    return matches[0]

def unit_root():
    unit = os.environ.get("B38M_UNIT", "")
    if (os.environ.get("GITHUB_ACTIONS") != "true" or
        os.environ.get("B38M_FAKE_CI_ONLY") != "1" or
        os.geteuid() == 0 or not UNIT.fullmatch(unit)):
        deny("EXPLICIT_UNPRIVILEGED_CI_UNIT_REQUIRED")
    relative = Path(self_cgroup())
    # Entry helper is initially in the service root; no actuation from an
    # arbitrary service or the host cgroup root is permitted.
    if relative.name != unit or ".." in relative.parts:
        deny("NOT_DEDICATED_SERVICE_ROOT")
    root = CGROOT / str(relative).lstrip("/")
    if root.resolve(strict=True) != root or not (root / "cgroup.controllers").is_file():
        deny("UNIT_ROOT_INVALID")
    return root

def group_path(root, nonce):
    if type(nonce) is not str or not NONCE.fullmatch(nonce):
        deny("INVALID_ATTEMPT_NAME")
    return root / ("b38m-" + nonce)

def identity(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or path.is_symlink():
        deny("ATTEMPT_DIRECTORY_INVALID")
    return (info.st_dev, info.st_ino)

@contextmanager
def group_fd(root, nonce, expected):
    path = group_path(root, nonce)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        s = os.fstat(fd)
        if (s.st_dev, s.st_ino) != expected or identity(path) != expected:
            deny("ATTEMPT_DIRECTORY_IDENTITY_CHANGED")
        if identity(root) == expected:
            deny("REFUSE_SERVICE_ROOT")
        yield fd
    finally:
        os.close(fd)

def read_control(fd, name):
    if name not in ("cgroup.events", "cgroup.procs"):
        deny("CONTROL_READ_DENIED")
    f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
    with os.fdopen(f, "rb") as stream:
        data = stream.read(65537)
    if len(data) > 65536:
        deny("CONTROL_READ_TOO_LARGE")
    return data.decode("ascii")

def write_control(fd, name, value):
    if (name, value) not in (("cgroup.kill", b"1\n"), ("cgroup.procs", b"0\n")):
        deny("CONTROL_WRITE_DENIED")
    f = os.open(name, os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
    try:
        if os.write(f, value) != len(value):
            deny("CONTROL_WRITE_SHORT")
    finally:
        os.close(f)

def parse_populated(data):
    matches = [line.split() for line in data.splitlines()
               if line.split() and line.split()[0] == "populated"]
    if len(matches) != 1 or len(matches[0]) != 2 or matches[0][1] not in ("0", "1"):
        deny("CGROUP_EVENTS_INVALID")
    return matches[0][1] == "1"

def populated(fd):
    return parse_populated(read_control(fd, "cgroup.events"))

def wait_empty(fd):
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        if not populated(fd):
            return
        time.sleep(.025)
    deny("CGROUP_STILL_POPULATED")

def db_open(path):
    conn = sqlite3.connect(path, isolation_level=None, timeout=3)
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("""CREATE TABLE IF NOT EXISTS stop_intent(
        nonce TEXT PRIMARY KEY, device INTEGER NOT NULL, inode INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN
          ('RUNNING','STOP_REQUESTED','STOP_OBSERVED'))
    )""")
    return conn

def row(conn, nonce):
    result = conn.execute("SELECT device,inode,state FROM stop_intent WHERE nonce=?",
                          (nonce,)).fetchone()
    if result is None:
        deny("UNKNOWN_STOP_INTENT")
    return result

def transition(conn, nonce, before, after):
    if (before, after) not in (("RUNNING", "STOP_REQUESTED"),
                              ("STOP_REQUESTED", "STOP_OBSERVED")):
        deny("INVALID_STOP_TRANSITION")
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("UPDATE stop_intent SET state=? WHERE nonce=? AND state=?",
                        (after, nonce, before)).rowcount != 1:
            deny("STOP_STATE_CONFLICT")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise

def child_env():
    return {**ENV, "GITHUB_ACTIONS": "true", "B38M_FAKE_CI_ONLY": "1",
            "B38M_UNIT": os.environ["B38M_UNIT"]}

def load_s1():
    file = HERE.parent / "test-pxd-exec-s1-isolation.py"
    spec = importlib.util.spec_from_file_location("b38m_s1", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

# Benign, bounded S1 workload. The controller never receives child PIDs.
# A forked child calls setsid and creates a grandchild, demonstrating why
# the process group alone is an insufficient ownership primitive.
PROGRAM = r"""
import os, pathlib, time
role = "parent"
if os.fork() == 0:
    os.setsid()
    role = "new-session"
    if os.fork() == 0:
        role = "grandchild"
p = pathlib.Path("/scratch") / (role + ".ready")
p.write_text(NONCE)
for n in range(600):
    time.sleep(.05)
"""

def enter_sandbox(db, nonce, fixture):
    root = unit_root()
    s1 = load_s1()
    s1.trusted_bwrap_binary()
    if fixture != db.parent / "sandbox":
        deny("FIXTURE_PATH_INVALID")
    with closing(db_open(db)) as conn:
        dev, ino, state = row(conn, nonce)
        if state != "RUNNING":
            deny("LAUNCH_NOT_RUNNING")
    # This is cooperating fixture enrollment before sandbox execution,
    # not an atomic production cancel/spawn lease.
    with group_fd(root, nonce, (dev, ino)) as fd:
        write_control(fd, "cgroup.procs", b"0\n")
    expected = "/" + str(group_path(root, nonce).relative_to(CGROOT))
    if self_cgroup() != expected:
        deny("ENROLLMENT_NOT_OBSERVED")
    cmd = s1.build_command(fixture, "NONCE = " + repr(nonce) + "\n" + PROGRAM)
    os.execve(cmd[0], cmd, s1.ENVIRONMENT)

def controller(db, nonce, action):
    root = unit_root()
    with closing(db_open(db)) as conn:
        dev, ino, state = row(conn, nonce)
        with group_fd(root, nonce, (dev, ino)) as fd:
            if action == "request-crash":
                if state != "RUNNING" or not populated(fd):
                    deny("RUNNING_GROUP_REQUIRED")
                transition(conn, nonce, "RUNNING", "STOP_REQUESTED")
                # Actual process exit, no inherited handle in successor.
                os._exit(77)
            if state != "STOP_REQUESTED":
                deny("PENDING_STOP_REQUIRED")
            if populated(fd):
                write_control(fd, "cgroup.kill", b"1\n")
            wait_empty(fd)
            if action == "kill-crash":
                # Crash after kernel emptiness but before durable acknowledgment.
                os._exit(78)
            if action != "recover":
                deny("CONTROLLER_ACTION_INVALID")
            transition(conn, nonce, "STOP_REQUESTED", "STOP_OBSERVED")
            print(json.dumps({"state": "STOP_OBSERVED",
                  "kernelGroupEmpty": True, "recoveryControllerPid": os.getpid(),
                  "providerCalls": 0, "productionReady": False}), flush=True)
            return 0

def run_controller(db, nonce, action, expected):
    result = subprocess.run([PYTHON, "-B", str(HERE), "--controller", action,
                            "--db", str(db), "--nonce", nonce],
                            env=child_env(), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=TIMEOUT + 3, close_fds=True)
    if result.returncode != expected:
        # The script prints only fixed test diagnostics; no arbitrary data.
        deny("CONTROLLER_" + action.upper().replace("-", "_") +
             "_EXIT_" + str(result.returncode) + "_" +
             result.stderr.decode("utf-8", errors="replace")[-500:])
    return result.stdout

def run_case(crash_after_kill):
    root = unit_root()
    nonce = secrets.token_hex(16)
    group = group_path(root, nonce)
    group.mkdir(mode=0o700)
    owned = identity(group)
    proc = None
    try:
        with tempfile.TemporaryDirectory(prefix="b38m-ci-") as td:
            work = Path(td).resolve(strict=True)
            db = work / "intent.sqlite"
            fixture = work / "sandbox"
            fixture.mkdir(mode=0o700)
            for name in ("patient", "scratch", "private"):
                (fixture / name).mkdir(mode=0o700)
            with closing(db_open(db)) as conn:
                conn.execute("INSERT INTO stop_intent VALUES (?,?,?,?)",
                             (nonce, *owned, "RUNNING"))
            with group_fd(root, nonce, owned) as fd:
                if populated(fd):
                    deny("FRESH_GROUP_NOT_EMPTY")
                # Probe core file presence/permissions in this exact delegated
                # leaf; do not conflate pids resource controller with kill.
                probe = os.open("cgroup.kill", os.O_WRONLY | os.O_NOFOLLOW,
                                dir_fd=fd)
                os.close(probe)
            proc = subprocess.Popen([PYTHON, "-B", str(HERE), "--enter",
                    "--db", str(db), "--nonce", nonce, "--fixture", str(fixture)],
                    env=child_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE, close_fds=True, start_new_session=True)
            deadline = time.monotonic() + TIMEOUT
            names = ("parent", "new-session", "grandchild")
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    deny("SANDBOX_EARLY_EXIT_" + proc.stderr.read(500).decode(errors="replace"))
                try:
                    if all((fixture / "scratch" / (n + ".ready")).read_text() == nonce
                           for n in names):
                        break
                except FileNotFoundError:
                    pass
                time.sleep(.025)
            else:
                deny("THREE_FAKE_ROLES_NOT_READY")
            # Census is only a pre-stop sanity check, not the proof of emptiness.
            with group_fd(root, nonce, owned) as fd:
                members = read_control(fd, "cgroup.procs").splitlines()
                if not populated(fd) or len(members) < 3 or str(os.getpid()) in members:
                    deny("OWNED_GROUP_MEMBERSHIP_INVALID")
            run_controller(db, nonce, "request-crash", 77)
            with closing(db_open(db)) as conn:
                if row(conn, nonce)[2] != "STOP_REQUESTED":
                    deny("CRASH_LOST_STOP_INTENT")
            with group_fd(root, nonce, owned) as fd:
                if not populated(fd):
                    deny("GROUP_DID_NOT_SURVIVE_CONTROLLER_CRASH")
            if crash_after_kill:
                run_controller(db, nonce, "kill-crash", 78)
                with group_fd(root, nonce, owned) as fd:
                    if populated(fd):
                        deny("POST_KILL_CRASH_GROUP_NOT_EMPTY")
                with closing(db_open(db)) as conn:
                    if row(conn, nonce)[2] != "STOP_REQUESTED":
                        deny("PRE_ACK_CRASH_STATE_INVALID")
            output = run_controller(db, nonce, "recover", 0)
            receipt = json.loads(output)
            if (receipt["state"] != "STOP_OBSERVED" or
                receipt["kernelGroupEmpty"] is not True or
                receipt["providerCalls"] != 0 or receipt["productionReady"] is not False):
                deny("RECOVERY_RECEIPT_INVALID")
            proc.wait(timeout=TIMEOUT)
            with group_fd(root, nonce, owned) as fd:
                if populated(fd):
                    deny("GROUP_REPOPULATED")
            with closing(db_open(db)) as conn:
                if row(conn, nonce)[2] != "STOP_OBSERVED":
                    deny("STOP_NOT_DURABLE")
                try:
                    transition(conn, nonce, "STOP_REQUESTED", "STOP_OBSERVED")
                except Refused:
                    pass
                else:
                    deny("DUPLICATE_STOP_FINALIZED")
            return {"controllerCrashObserved": True, "crashAfterKill": crash_after_kill,
                    "freshControllerRecovered": True, "kernelGroupEmpty": True,
                    "threeSandboxRolesReady": True, "stopIntentDurable": True,
                    "stopObservationDurable": True, "wrapperReaped": True}
    finally:
        # Scope cleanup only to this freshly-created, identity-checked leaf.
        with group_fd(root, nonce, owned) as fd:
            if populated(fd):
                write_control(fd, "cgroup.kill", b"1\n")
                wait_empty(fd)
        if proc is not None:
            proc.wait(timeout=TIMEOUT)
            if proc.stderr is not None:
                proc.stderr.close()
        group.rmdir()

class Tests(unittest.TestCase):
    def test_strict_event_parser(self):
        self.assertTrue(parse_populated("populated 1\nfrozen 0\n"))
        self.assertFalse(parse_populated("populated 0\n"))
        for bad in ("", "populated 2", "populated 0\npopulated 1", "populated"):
            with self.subTest(bad=bad), self.assertRaises(Refused):
                parse_populated(bad)

    def test_path_names_refused(self):
        for bad in ("", "../escape", "/", "a"*31, "z"*32, None):
            with self.subTest(bad=bad), self.assertRaises(Refused):
                group_path(Path("/tmp"), bad)

    def test_ci_authority_required(self):
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(Refused):
            unit_root()

    def test_control_operations_closed(self):
        for name,value in (("cgroup.kill", b"0\n"), ("cgroup.procs", b"123\n"),
                           ("../cgroup.kill", b"1\n"), ("anything", b"1\n")):
            with self.subTest(name=name), self.assertRaises(Refused):
                write_control(-1, name, value)

    def test_group_identity_mismatch_refused(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            nonce = "b"*32
            group_path(root, nonce).mkdir()
            with self.assertRaises(Refused):
                with group_fd(root, nonce, (-1,-1)):
                    self.fail("wrong group was accepted")

    def test_monotonic_stop_and_restart(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "fixture.sqlite"
            nonce = "a"*32
            with closing(db_open(db)) as conn:
                conn.execute("INSERT INTO stop_intent VALUES (?,?,?,?)",
                             (nonce,1,2,"RUNNING"))
                with self.assertRaises(Refused):
                    transition(conn, nonce, "RUNNING", "STOP_OBSERVED")
                transition(conn, nonce, "RUNNING", "STOP_REQUESTED")
            with closing(db_open(db)) as conn:
                self.assertEqual(row(conn,nonce), (1,2,"STOP_REQUESTED"))
                transition(conn, nonce, "STOP_REQUESTED", "STOP_OBSERVED")
                with self.assertRaises(Refused):
                    transition(conn, nonce, "STOP_REQUESTED", "STOP_OBSERVED")

def main():
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--unit", action="store_true")
    mode.add_argument("--smoke", action="store_true")
    mode.add_argument("--enter", action="store_true")
    mode.add_argument("--controller", choices=("request-crash","kill-crash","recover"))
    p.add_argument("--db", type=Path)
    p.add_argument("--nonce")
    p.add_argument("--fixture", type=Path)
    a = p.parse_args()
    if a.unit:
        return 0 if unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    if a.enter or a.controller:
        unit_root()
        if a.db is None or a.nonce is None or not NONCE.fullmatch(a.nonce):
            deny("INTERNAL_ARGUMENTS_REQUIRED")
        if a.enter:
            return enter_sandbox(a.db, a.nonce, a.fixture)
        return controller(a.db, a.nonce, a.controller)
    before = run_case(False)
    after = run_case(True)
    print(json.dumps({"state":"B38M_FAKE_CGROUP_RECOVERY_PASS",
          "cases":[before,after], "delegatedCiUnitOnly":True,
          "completeOwnedFixtureCgroupEmpty":True,
          "nonBypassableProductionCustody":False, "rebootRecoveryCertified":False,
          "physicalCancelSpawnAtomic":False, "authenticatedB33Witness":False,
          "providerCalls":0, "productionReady":False}, sort_keys=True), flush=True)
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Refused as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
