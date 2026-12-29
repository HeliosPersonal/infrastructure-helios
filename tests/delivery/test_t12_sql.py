"""Exercise the T12 SQL against disposable PostgreSQL 18, without TCP or a cluster."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

SQL = Path(__file__).resolve().parent / "live" / "sql"


class T12SqlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name in ("psql", "initdb", "pg_ctl"):
            if not shutil.which(name):
                raise unittest.SkipTest(f"PostgreSQL 18 tool {name} is unavailable")
            version = subprocess.run([name, "--version"], capture_output=True, text=True, check=True).stdout
            if not re.search(r"\b18(?:\.|\b)", version):
                raise unittest.SkipTest(f"{name} is not PostgreSQL 18: {version.strip()}")
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            raise unittest.SkipTest("initdb refuses to run as root")
        cls.tmp = tempfile.TemporaryDirectory(prefix="t12-pg-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.directory = Path(cls.tmp.name)
        cls.env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        cls.run_command(["initdb", "-D", str(cls.directory / "data"), "-A", "trust", "-U", "postgres"])
        cls.run_command(["pg_ctl", "-D", str(cls.directory / "data"), "-o",
                         f"-k {cls.directory} -c listen_addresses=''", "-l", str(cls.directory / "server.log"), "-w", "start"])
        cls.addClassCleanup(cls.stop_server)

    @classmethod
    def run_command(cls, args, **kwargs):
        result = subprocess.run(args, env=cls.env, capture_output=True, text=True, **kwargs)
        if result.returncode:
            raise AssertionError(f"{args[0]} failed ({result.returncode}): {result.stderr}")
        return result

    @classmethod
    def stop_server(cls):
        cls.run_command(["pg_ctl", "-D", str(cls.directory / "data"), "-m", "immediate", "-w", "stop"])

    def psql(self, database, user="postgres", *, sql=None, file=None):
        args = ["psql", "-X", "-q", "-h", str(self.directory), "-U", user,
                "-d", database, "-v", "ON_ERROR_STOP=1", "-At", "-F", "\t"]
        if file:
            args += ["-f", str(SQL / file)]
        else:
            args += ["-f", "-"]
        return self.run_command(args, input=sql)

    def test_bootstrap_and_verification_positive_and_negative(self):
        bootstrap = ("\\set migrator_pw 'example1'\n\\set app_pw 'example2'\n"
                     "\\set backup_pw 'example3'\n" + (SQL / "olympus-bootstrap.sql").read_text())
        self.psql("postgres", sql=bootstrap)
        self.psql("postgres", sql=bootstrap)  # Existing objects must be safe to re-run.
        roles = self.psql("production_olympus", file="olympus-verify.sql").stdout.splitlines()
        self.assertEqual(roles, ["db_roles\tt", "db_schema_owner\tt", "db_no_memberships\tt"])
        app = self.psql("production_olympus", "olympus_app", file="olympus-verify-app.sql")
        self.assertEqual(app.stdout.strip(), "db_app_ddl_denied\tt")
        self.assertEqual(app.stderr.count("permission denied"), 2)
        neighbor = self.psql("postgres", file="olympus-verify-neighbor.sql").stdout.splitlines()
        self.assertEqual(neighbor, [f"db_neighbors_unreadable\tpostgres\t{role}\tt" for role in
                                    ("olympus_app", "olympus_backup", "olympus_migrator")])

        self.psql("production_olympus", sql="GRANT CREATE ON SCHEMA public TO olympus_app;")
        app = self.psql("production_olympus", "olympus_app", file="olympus-verify-app.sql")
        self.assertEqual(app.stdout.strip(), "db_app_ddl_denied\tf")
        self.assertEqual(self.psql("production_olympus", sql="SELECT to_regclass('public.t12_ddl_probe') IS NULL;").stdout.strip(), "t")
        self.psql("postgres", sql="CREATE TABLE public.t12_neighbor_probe (id int); GRANT SELECT ON public.t12_neighbor_probe TO olympus_app;")
        neighbor = self.psql("postgres", file="olympus-verify-neighbor.sql").stdout.splitlines()
        self.assertIn("db_neighbors_unreadable\tpostgres\tolympus_app\tf", neighbor)
        self.psql("postgres", sql="GRANT pg_monitor TO olympus_app;")
        roles = self.psql("production_olympus", file="olympus-verify.sql").stdout.splitlines()
        self.assertIn("db_no_memberships\tf", roles)

    def test_role_timeouts_accept_milliseconds_and_detect_drift(self):
        bootstrap = ("\\set migrator_pw 'example1'\n\\set app_pw 'example2'\n"
                     "\\set backup_pw 'example3'\n" + (SQL / "olympus-bootstrap.sql").read_text())
        self.psql("postgres", sql=bootstrap)
        for statement, idle, expected in (("15000", "30000", "t"),
                                          ("15000ms", "30000ms", "t"),
                                          ("14999", "30000", "f")):
            with self.subTest(statement=statement, idle=idle):
                self.psql("postgres", sql=f"ALTER ROLE olympus_app SET statement_timeout = '{statement}'; "
                          f"ALTER ROLE olympus_app SET idle_in_transaction_session_timeout = '{idle}';")
                roles = self.psql("production_olympus", file="olympus-verify.sql").stdout.splitlines()
                self.assertIn(f"db_roles\t{expected}", roles)


if __name__ == "__main__":
    unittest.main()
