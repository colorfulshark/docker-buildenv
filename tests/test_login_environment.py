import shlex
import subprocess
import unittest

from test_create import ProjectFixture, ROOT


class LoginEnvironmentTests(ProjectFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.create().returncode, 0)
        (self.rootfs() / ".buildenv").touch()
        self.etc = self.rootfs() / "etc"
        self.etc.mkdir()
        script = subprocess.check_output([
            "bash", "-c", 'source "$1" help >/dev/null; login_environment_script',
            "bash", str(ROOT / "buildenv"),
        ], env=self.env, text=True)
        self.script = script.replace("/etc", shlex.quote(str(self.etc)))

    def configure(self):
        return subprocess.run(["sh", "-c", self.script], env=self.env,
                              text=True, capture_output=True)

    def test_preserves_other_settings_and_is_idempotent(self):
        environment = self.etc / "environment"
        environment.write_text('# login settings\nPATH="/usr/bin:/bin"\n'
                               'container=podman\n export container = "lxc"\n'
                               'container_extra=keep\n')
        for _ in range(2):
            result = self.configure()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(environment.read_text(),
                             '# login settings\nPATH="/usr/bin:/bin"\n'
                             'container_extra=keep\ncontainer=docker\n')
            self.assertEqual(list(self.etc.glob(".buildenv-environment.*")), [])

    def test_clean_shell_obtains_exported_variable_without_pam(self):
        self.assertEqual(self.configure().returncode, 0)
        self.assertEqual((self.etc / "environment").read_text(), "container=docker\n")
        profile = self.etc / "profile.d/buildenv.sh"
        self.assertEqual(profile.stat().st_mode & 0o777, 0o644)
        clean_env = self.env.copy()
        clean_env.pop("container", None)
        for shell in ["sh", "bash"]:
            result = subprocess.run([
                shell, "-c", '. "$1"; exec sh -c \'printf "%s" "$container"\'',
                shell, str(profile),
            ], env=clean_env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "docker")

    def test_existing_environment_symlink_and_permissions_are_preserved(self):
        target = self.etc / "login-environment"
        target.write_text('LANG="C.UTF-8"')
        target.chmod(0o640)
        (self.etc / "environment").symlink_to(target.name)
        result = self.configure()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.etc / "environment").is_symlink())
        self.assertEqual(target.stat().st_mode & 0o777, 0o640)
        self.assertEqual(target.read_text(), 'LANG="C.UTF-8"\ncontainer=docker\n')

    def test_new_and_existing_containers_are_configured_before_attaching(self):
        for new in [False, True]:
            with self.subTest(new=new):
                self.log.unlink(missing_ok=True)
                if new:
                    self.env["TEST_NEW_CONTAINER"] = "1"
                result = self.run_function("start_project")
                self.assertEqual(result.returncode, 0, result.stderr)
                commands = self.commands()
                setup = next(row for row in commands if row[:4] == ["docker", "exec", "--user", "0"])
                self.assertEqual(setup[4:7], ["test-container", "/bin/sh", "-c"])
                self.assertIn("container=docker", setup[7])
                attach = next(row for row in commands if row[:3] == ["docker", "exec", "-it"])
                self.assertLess(commands.index(setup), commands.index(attach))

    def test_configuration_failure_is_reported_before_attaching(self):
        self.stub("docker", '''import sys
args = sys.argv[1:]
if args[0] == "ps":
    print("test-container")
if args[:3] == ["exec", "--user", "0"]:
    sys.exit(17)
if args[:2] == ["exec", "-it"]:
    print("unexpected attach", file=sys.stderr)
''')
        result = self.run_function("start_project")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("failed to configure login environment", result.stderr)
        self.assertNotIn("unexpected attach", result.stderr)


if __name__ == "__main__":
    unittest.main()
