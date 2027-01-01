from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parent.parent))

import compose_service  # noqa: E402
import deploy_service  # noqa: E402
import docker_service  # noqa: E402
from deploy_service import DeployForm  # noqa: E402


class TempDirTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)


class PortTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(deploy_service.parse_ports(""), {})
        self.assertEqual(
            deploy_service.parse_ports("8080:80, 8081:80,127.0.0.1:53:53/udp"),
            {"80/tcp": [8080, 8081], "53/udp": [("127.0.0.1", 53)]},
        )

    def test_invalid(self):
        for spec in ("8080", "a:80", "0:80", "80:70000", "80:80/icmp", "1:2:3:4", "80:80,80:81"):
            with self.subTest(spec), self.assertRaises(ValueError):
                deploy_service.parse_ports(spec)

    def test_same_port_on_tcp_and_udp(self):
        self.assertEqual(deploy_service.host_ports(deploy_service.parse_ports("53:53,53:53/udp")),
                         {(53, "tcp"), (53, "udp")})


class DeployTests(TempDirTest):
    def form(self, **kwargs):
        (self.dir / "main.py").write_text("print(1)")
        return DeployForm(**{"app_type": "python", "source": str(self.dir), "tag": "app:latest",
                             "entry_script": "main.py", **kwargs})

    def test_env_file(self):
        f = self.dir / ".env"
        f.write_text("# note\nexport A=1\nB='two words'\nC=x=y\nbroken\n\nD=\n")
        self.assertEqual(deploy_service.parse_env_file(str(f)), {"A": "1", "B": "two words", "C": "x=y", "D": ""})

    def test_valid_form(self):
        self.assertEqual(deploy_service.validate(self.form(), []), {})

    def test_field_errors(self):
        existing = [{"name": "web", "host_ports": [(8080, "tcp")]}]
        cases = {
            "source": {"source": "/does/not/exist"},
            "entry_script": {"entry_script": "../../etc/passwd"},
            "tag": {"tag": "Not Valid"},
            "name": {"name": "web"},
            "ports": {"ports": "8080:80"},
            "env_file": {"env_file": "/does/not/exist"},
            "dockerfile": {"dockerfile": "/does/not/exist"},
        }
        for field, change in cases.items():
            with self.subTest(field):
                self.assertEqual(list(deploy_service.validate(self.form(**change), existing)), [field])

    def test_tags(self):
        for tag in ("app", "app:1.0", "me/my-app:latest", "localhost:5000/a/b:x"):
            self.assertTrue(deploy_service.TAG_RE.fullmatch(tag), tag)
        for tag in ("", "App", "app:", "a b", "-app"):
            self.assertFalse(deploy_service.TAG_RE.fullmatch(tag), tag)

    def test_context_skips_environments_and_uses_template(self):
        env = self.dir / "my-env"
        env.mkdir()
        (env / "pyvenv.cfg").touch()
        (self.dir / "Dockerfile").write_text("FROM other")
        with tempfile.TemporaryDirectory() as ctx:
            args = deploy_service.prepare_context(self.form(), Path(ctx))
            self.assertEqual(sorted(p.name for p in Path(ctx).iterdir()), ["Dockerfile", "main.py"])
            self.assertIn("python:", (Path(ctx) / "Dockerfile").read_text())
        self.assertEqual(args, {"ENTRY_SCRIPT": "main.py"})


class DockerTests(unittest.TestCase):
    def test_usage(self):
        usage = docker_service.compute_usage({
            "cpu_stats": {"cpu_usage": {"total_usage": 300}, "system_cpu_usage": 2000, "online_cpus": 4},
            "precpu_stats": {"cpu_usage": {"total_usage": 200}, "system_cpu_usage": 1000},
            "memory_stats": {"usage": 300 * 1024**2, "limit": 1000 * 1024**2, "stats": {"inactive_file": 100 * 1024**2}},
        })
        self.assertEqual(usage, {"cpu_pct": 40.0, "mem_pct": 20.0, "mem_used_mb": 200.0, "mem_limit_mb": 1000.0})

    def test_usage_of_stopped_container(self):
        self.assertEqual(set(docker_service.compute_usage({}).values()), {0.0})

    def test_ports_merge_ipv4_and_ipv6(self):
        ports = [{"PrivatePort": 80, "PublicPort": 8080, "Type": "tcp", "IP": ip} for ip in ("0.0.0.0", "::")]
        self.assertEqual(docker_service.format_ports([*ports, {"PrivatePort": 443, "Type": "tcp"}]),
                         "8080→80/tcp, 443/tcp")

    def test_split_lines_across_chunks(self):
        raw = "héllo\r\n\x1b[31mred\x1b[0m\n10%\r20%\nend".encode()
        self.assertEqual(list(docker_service.split_lines(raw[i:i + 1] for i in range(len(raw)))),
                         ["héllo", "red", "20%", "end"])

    def test_image_rows(self):
        rows = docker_service.image_rows(
            [{"Id": "sha256:a", "RepoTags": ["b:1", "a:1"]}, {"Id": "sha256:c", "RepoTags": ["<none>:<none>"]}],
            [{"image_id": "sha256:a", "name": "web"}],
        )
        self.assertEqual([(r["key"], r["used_by"], r["shared"], r["dangling"]) for r in rows],
                         [("a:1", "web", True, False), ("b:1", "web", True, False), ("sha256:c", "", False, True)])


class ComposeTests(TempDirTest):
    def test_parse_and_merge(self):
        known = compose_service.parse_projects('[{"Name":"p","Status":"running(1)","ConfigFiles":"/a.yml,/b.yml"}]')
        self.assertEqual(known, [{"name": "p", "status": "running(1)", "files": ["/a.yml", "/b.yml"]}])
        merged = compose_service.merge_projects(known, {"/a.yml": "p", "/n.yml": "new"})
        self.assertEqual([(p["name"], p["added"]) for p in merged], [("new", ["/n.yml"]), ("p", ["/a.yml"])])
        self.assertEqual(compose_service.parse_projects("[]"), [])

    def test_commands(self):
        f = self.dir / "compose.yaml"
        f.touch()
        project = {"name": "p", "files": [str(f)]}
        self.assertEqual(compose_service.command(project, "up")[-4:], ["-f", str(f), "up", "-d"])
        down = compose_service.command(project, "down")
        self.assertFalse({"-v", "--volumes"} & set(down))
        f.unlink()
        self.assertNotIn("-f", compose_service.command(project, "down"))
        with self.assertRaises(compose_service.ComposeError):
            compose_service.command(project, "up")


if __name__ == "__main__":
    unittest.main()
