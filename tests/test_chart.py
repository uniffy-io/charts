"""Checks on the rendered chart. UPDATE_EXPECTED=1 rewrites the expected output."""

import base64
import hmac
import json
import os
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor

import yaml
from chart import CHART, EXPECTED, VALUE_SETS, VALUES, containers, find, helm, pods, render, render_text, secrets_of

STORES = {
    "postgres": {"UNIFFY_POSTGRES_PASSWORD"},
    "valkey": {"UNIFFY_VALKEY_PASSWORD"},
    "storage": {"UNIFFY_S3_ACCESS_KEY", "UNIFFY_S3_SECRET_KEY"},
    "search": {"UNIFFY_MEILISEARCH_API_KEY"},
}
ALL_STORES = set().union(*STORES.values())
# Written out by hand, so that a change of files/process-access.yaml must be made twice.
ACCESS = {
    ("backend", "wait-for-schema"): STORES["postgres"],
    ("backend", "backend"): ALL_STORES
    | {"UNIFFY_MASTER_KEY", "UNIFFY_JWT_SECRET_KEY", "UNIFFY_LIVEKIT_API_SECRET", "UNIFFY_TURN_SHARED_SECRET", "UNIFFY_STRIPE_WEBHOOK_SECRET"},
    ("worker-core", "wait-for-schema"): STORES["postgres"],
    ("worker-core", "worker-core"): ALL_STORES
    | {"UNIFFY_MASTER_KEY", "UNIFFY_JWT_SECRET_KEY", "UNIFFY_LIVEKIT_API_SECRET", "UNIFFY_SMTP_PASSWORD"},
    ("worker-egress", "wait-for-schema"): STORES["postgres"],
    ("worker-egress", "worker-egress"): ALL_STORES
    | {
        "UNIFFY_MASTER_KEY",
        "UNIFFY_STRIPE_API_KEY",
        "UNIFFY_GOOGLE_CALENDAR_CLIENT_SECRET",
        "UNIFFY_MICROSOFT_CALENDAR_CLIENT_SECRET",
        "HTTPS_PROXY",
    },
    ("worker-media", "worker-media"): STORES["valkey"] | STORES["storage"],
    ("migrate", "migrate"): STORES["storage"]
    | {
        "UNIFFY_POSTGRES_MIGRATION_PASSWORD",
        "UNIFFY_MEILISEARCH_MASTER_KEY",
        "UNIFFY_MASTER_KEY",
        "UNIFFY_INITIAL_ADMIN_PASSWORD",
        "UNIFFY_INITIAL_PLATFORM_ADMIN_PASSWORD",
    },
    ("frontend", "frontend"): set(),
    ("test", "test"): set(),
    ("livekit", "livekit"): {"UNIFFY_LIVEKIT_API_SECRET", "REDIS_PASSWORD"},
    ("valkey", "valkey"): set(),
    ("postgres", "setup"): {"UNIFFY_POSTGRES_MIGRATION_PASSWORD", "UNIFFY_POSTGRES_PASSWORD_API", "UNIFFY_POSTGRES_PASSWORD_CORE", "UNIFFY_POSTGRES_PASSWORD_EGRESS"},
    ("postgres", "postgres"): set(),
    ("storage", "setup"): {f"UNIFFY_S3_SECRET_KEY_{process}" for process in ("API", "CORE", "EGRESS", "MEDIA", "MIGRATE")},
    ("storage", "storage"): set(),
    ("search", "setup"): {"MEILI_MASTER_KEY"},
    ("search", "search"): {"MEILI_MASTER_KEY"},
}
# The logins at the storage of the chart have fixed names.
FIXED_NAMES = {"UNIFFY_S3_ACCESS_KEY"}
CALLS = ("calls.enabled=true",)
EXTERNAL_LIVEKIT = ("calls.enabled=true", "livekit.enabled=false")
DIRECT = ("calls.enabled=true", "calls.media.externalIP=203.0.113.10")
OPTIONAL_FEATURES = {
    "UNIFFY_LIVEKIT_API_SECRET",
    "UNIFFY_TURN_SHARED_SECRET",
    "UNIFFY_STRIPE_WEBHOOK_SECRET",
    "UNIFFY_STRIPE_API_KEY",
    "UNIFFY_SMTP_PASSWORD",
    "UNIFFY_GOOGLE_CALENDAR_CLIENT_SECRET",
    "UNIFFY_MICROSOFT_CALENDAR_CLIENT_SECRET",
    "HTTPS_PROXY",
}


class ExpectedOutput(unittest.TestCase):
    def test_matches(self) -> None:
        for name in VALUE_SETS:
            with self.subTest(name):
                path = EXPECTED / f"{name}.yaml"
                if os.environ.get("UPDATE_EXPECTED"):
                    EXPECTED.mkdir(exist_ok=True)
                    path.write_text(render_text(name))
                self.assertEqual(path.read_text(), render_text(name), "review it, then run with UPDATE_EXPECTED=1")


class SecretAccess(unittest.TestCase):
    def assert_access(self, value_set: str, without: set[str]) -> None:
        for component, pod in pods(render(value_set)).items():
            for container in containers(pod):
                if container["name"] == "users":
                    continue
                with self.subTest(value_set, component=component, container=container["name"]):
                    self.assertEqual(set(secrets_of(container)), ACCESS[component, container["name"]] - without)

    def test_each_container_gets_only_its_row(self) -> None:
        self.assert_access("full", set())

    def test_a_feature_that_is_off_brings_no_secret(self) -> None:
        self.assert_access("minimal", OPTIONAL_FEATURES)
        self.assert_access("shared-logins", OPTIONAL_FEATURES - {"UNIFFY_LIVEKIT_API_SECRET"})
        self.assert_access("direct-calls", OPTIONAL_FEATURES - {"UNIFFY_LIVEKIT_API_SECRET"})
        self.assert_access("calls", OPTIONAL_FEATURES - {"UNIFFY_LIVEKIT_API_SECRET"})
        self.assert_access("lab", OPTIONAL_FEATURES - {"UNIFFY_LIVEKIT_API_SECRET"} | FIXED_NAMES)

    def test_separate_logins_never_share_a_key(self) -> None:
        owners: dict[str, set[str]] = {}
        for component, pod in pods(render("full")).items():
            for container in containers(pod):
                for name, key in secrets_of(container).items():
                    if name in ALL_STORES - STORES["search"]:
                        owners.setdefault(key, set()).add(component)
        self.assertEqual({key: seen for key, seen in owners.items() if len(seen) > 1}, {})

    def test_no_secret_is_attached_as_a_whole(self) -> None:
        for name in VALUE_SETS:
            for component, pod in pods(render(name)).items():
                with self.subTest(name, component=component):
                    for container in containers(pod):
                        self.assertFalse([s for s in container.get("envFrom", []) if "secretRef" in s])
                    mounted = {v["secret"]["secretName"] for v in pod["volumes"] if "secret" in v} if "volumes" in pod else set()
                    self.assertLessEqual(mounted, {"postgres-ca", "storage-ca"})

    def test_names_are_unique_and_known(self) -> None:
        access = yaml.safe_load((CHART / "files" / "process-access.yaml").read_text())
        known = set(access["chartOwned"]) | set(access["secretKeys"]) | {"UNIFFY_POSTGRES_POOL_SIZE", "HTTPS_PROXY"}
        for name in VALUE_SETS:
            for component, pod in pods(render(name)).items():
                if component in {"postgres", "storage", "search", "valkey", "livekit", "test"}:
                    continue
                for container in containers(pod):
                    with self.subTest(name, component=component, container=container["name"]):
                        names = [env["name"] for env in container.get("env", [])]
                        self.assertEqual(len(names), len(set(names)))
                        self.assertLessEqual(set(names), known)


class Hardening(unittest.TestCase):
    def test_pods_are_locked_down(self) -> None:
        for name in VALUE_SETS:
            for component, pod in pods(render(name)).items():
                with self.subTest(name, component=component):
                    self.assertIs(pod["automountServiceAccountToken"], False)
                    self.assertIs(pod["enableServiceLinks"], False)
                    self.assertIs(pod["securityContext"]["runAsNonRoot"], True)
                    self.assertEqual(pod["securityContext"]["seccompProfile"], {"type": "RuntimeDefault"})
                    for container in containers(pod):
                        self.assertEqual(
                            container["securityContext"],
                            {
                                "allowPrivilegeEscalation": False,
                                "readOnlyRootFilesystem": True,
                                "capabilities": {"drop": ["ALL"]},
                            },
                        )
                        self.assertIn("memory", container["resources"]["limits"])

    def test_every_process_has_its_own_account(self) -> None:
        for name in ("full", "lab"):
            accounts = [pod["serviceAccountName"] for component, pod in pods(render(name)).items() if component != "test"]
            self.assertEqual(len(accounts), len(set(accounts)))


class Network(unittest.TestCase):
    def egress(self, component: str) -> list[dict]:
        return find(render("full"), "NetworkPolicy", f"uniffy-{component}")["spec"].get("egress", [])

    def test_every_pod_has_a_policy(self) -> None:
        for name in ("full", "lab"):
            items = render(name)
            covered = {
                item["spec"]["podSelector"]["matchLabels"]["app.kubernetes.io/component"]
                for item in items
                if item["kind"] == "NetworkPolicy"
            }
            self.assertEqual(covered, set(pods(items)) - {"test"})

    def test_stores_open_no_connection_at_all(self) -> None:
        items = render("lab")
        for store in ("postgres", "valkey", "storage", "search"):
            with self.subTest(store):
                policy = find(items, "NetworkPolicy", f"uniffy-{store}")["spec"]
                self.assertIn("Egress", policy["policyTypes"])
                self.assertNotIn("egress", policy)

    def test_only_egress_reaches_the_internet(self) -> None:
        for component in ("backend", "worker-core", "worker-media", "migrate", "frontend", "livekit"):
            with self.subTest(component):
                self.assertNotIn("ipBlock", yaml.safe_dump(self.egress(component)))
        blocks = [peer["ipBlock"] for peer in self.egress("worker-egress")[-1]["to"]]
        self.assertIn("169.254.0.0/16", blocks[0]["except"])
        self.assertEqual([b["cidr"] for b in blocks[2:]], ["10.20.0.0/16", "fd00:20::/64"])

    def test_ports_per_process(self) -> None:
        ports = {
            component: {port["port"] for rule in self.egress(component) for port in rule["ports"]}
            for component in ("backend", "worker-core", "worker-media", "migrate", "frontend", "livekit")
        }
        self.assertEqual(
            ports,
            {
                "backend": {53, 5432, 6379, 9000, 7700, 7880},
                "worker-core": {53, 5432, 6379, 9000, 7700, 7880, 25, 465, 587, 2525, 2465},
                "worker-media": {53, 6379, 9000},
                "migrate": {53, 5432, 9000, 7700},
                "frontend": set(),
                "livekit": {53, 6379, 8000},
            },
        )


class Behaviour(unittest.TestCase):
    def test_grace_covers_the_drain(self) -> None:
        self.assertEqual(pods(render("full"))["worker-egress"]["terminationGracePeriodSeconds"], 315)
        self.assertEqual(pods(render("minimal"))["worker-egress"]["terminationGracePeriodSeconds"], 35)

    def test_replicas_can_be_left_to_an_autoscaler(self) -> None:
        self.assertNotIn("replicas", find(render("shared-logins"), "Deployment", "uniffy-backend")["spec"])

    def test_migrate_job_is_renamed_by_a_new_setting(self) -> None:
        def job(*args: str) -> str:
            items = [i for i in yaml.safe_load_all(helm("minimal", *args).stdout) if i]
            return find(items, "Job", "uniffy-migrate")["metadata"]["name"]

        self.assertEqual(job(), job())
        self.assertNotEqual(job(), job("--set-string", "config.UNIFFY_INITIAL_ORG_NAME=Acme"))
        self.assertNotEqual(job(), job("--set", "image.tag=9.9.9"))

    def test_long_names_fit_into_labels(self) -> None:
        # Kubernetes adds a hash of up to 11 characters to the name of a StatefulSet.
        name = "a-very-long-release-name-for-a-team-in-a-big-company"
        for value_set in ("full", "lab"):
            items = [i for i in yaml.safe_load_all(helm(value_set, "--set", f"fullnameOverride={name}").stdout) if i]
            self.assertTrue(items)
            for item in items:
                self.assertLessEqual(len(item["metadata"]["name"]), 52, item["metadata"]["name"])

    def test_numbers_are_written_out(self) -> None:
        items = render("lab")
        self.assertIn("maxmemory 1000000000\n", find(items, "ConfigMap", "uniffy-valkey")["data"]["valkey.conf"])
        self.assertIn("max_connections = '1000000'\n", find(items, "ConfigMap", "uniffy-postgres")["data"]["postgresql.conf"])


class OwnStores(unittest.TestCase):
    """The stores that the chart runs when their flag is on."""

    USERS = {
        "postgres": (5432, {"backend", "worker-core", "worker-egress", "migrate"}),
        "storage": (9000, {"backend", "worker-core", "worker-egress", "worker-media", "migrate"}),
        "search": (7700, {"backend", "worker-core", "worker-egress", "migrate"}),
    }

    def test_nothing_of_them_without_the_flag(self) -> None:
        for name in set(VALUE_SETS) - {"lab"}:
            names = {i["metadata"]["name"] for i in render(name)}
            for store in self.USERS:
                with self.subTest(name, store=store):
                    self.assertNotIn(f"uniffy-{store}", names)

    def test_every_process_gets_the_address_and_its_own_login(self) -> None:
        expected = {
            "UNIFFY_POSTGRES_HOST": "uniffy-postgres", "UNIFFY_POSTGRES_PORT": "5432", "UNIFFY_POSTGRES_DATABASE": "uniffy", "PGSSLMODE": "disable",
            "UNIFFY_S3_ENDPOINT_URL": "http://uniffy-storage:9000", "UNIFFY_S3_BUCKET_NAME": "uniffy-files", "UNIFFY_S3_USE_SSL": "false", "UNIFFY_S3_REGION": "us-east-1",
            "UNIFFY_MEILISEARCH_URL": "http://uniffy-search:7700", "UNIFFY_MEILISEARCH_INDEX_NAME": "uniffy",
        }
        logins = {}
        for component, pod in pods(render("lab")).items():
            for container in containers(pod):
                env = {e["name"]: e.get("value") for e in container.get("env", [])}
                for name in expected.keys() & env.keys():
                    self.assertEqual(env[name], expected[name])
                self.assertNotIn("PGSSLROOTCERT", env)
                for name in {"UNIFFY_POSTGRES_USER", "UNIFFY_POSTGRES_MIGRATION_USER", "UNIFFY_S3_ACCESS_KEY"} & env.keys():
                    logins.setdefault(component, set()).add(env[name])
        self.assertEqual(
            logins,
            {
                "backend": {"uniffy_api", "uniffy-api"},
                "worker-core": {"uniffy_core", "uniffy-core"},
                "worker-egress": {"uniffy_egress", "uniffy-egress"},
                "worker-media": {"uniffy-media"},
                "migrate": {"uniffy_owner", "uniffy-migrate"},
            },
        )

    def test_only_their_users_reach_them(self) -> None:
        items = render("lab")
        for store, (port, users) in self.USERS.items():
            with self.subTest(store):
                policy = find(items, "NetworkPolicy", f"uniffy-{store}")["spec"]
                self.assertIn("Egress", policy["policyTypes"])
                self.assertNotIn("egress", policy)
                (rule,) = policy["ingress"]
                self.assertEqual(rule["ports"], [{"protocol": "TCP", "port": port}])
                self.assertEqual({peer["podSelector"]["matchLabels"]["app.kubernetes.io/component"] for peer in rule["from"]}, users)
                for component in users:
                    egress = find(items, "NetworkPolicy", f"uniffy-{component}")["spec"]["egress"]
                    (rule,) = [r for r in egress if r["ports"] == [{"protocol": "TCP", "port": port}]]
                    self.assertEqual([p["podSelector"]["matchLabels"]["app.kubernetes.io/component"] for p in rule["to"]], [store])

    def test_none_of_them_calls_home(self) -> None:
        off = {"storage": ("RUSTFS_CHECK_UPDATES", "false"), "search": ("MEILI_NO_ANALYTICS", "true")}
        for store, (name, value) in off.items():
            for container in containers(pods(render("lab"))[store]):
                self.assertEqual({e["name"]: e.get("value") for e in container["env"]}[name], value)

    def test_a_new_setting_restarts_postgres(self) -> None:
        def checksum(*args: str) -> str:
            items = [i for i in yaml.safe_load_all(helm("lab", *args).stdout) if i]
            return find(items, "StatefulSet", "uniffy-postgres")["spec"]["template"]["metadata"]["annotations"]["checksum/config"]

        self.assertEqual(checksum(), checksum())
        self.assertNotEqual(checksum(), checksum("--set", "postgres.config.work_mem=32MB"))

    def test_everything_fits_on_one_small_server(self) -> None:
        # 4 processors and 8 GB of memory, of which the system and the Gateway need some.
        units = {"m": 0.001, "Mi": 1, "Gi": 1024}

        def number(value: str) -> float:
            return next((float(value.removesuffix(unit)) * factor for unit, factor in units.items() if value.endswith(unit)), None) or float(value)

        requests = {"cpu": 0.0, "memory": 0.0}
        for component, pod in pods(render("lab")).items():
            if component != "test":
                for name in requests:
                    requests[name] += sum(number(str(c["resources"]["requests"][name])) for c in pod["containers"])
        self.assertLessEqual(requests["cpu"], 3)
        self.assertLessEqual(requests["memory"], 6 * 1024)


class GeneratedSecrets(unittest.TestCase):
    SECRETS = {
        "valkey": {"UNIFFY_VALKEY_PASSWORD_API", "UNIFFY_VALKEY_PASSWORD_CORE", "UNIFFY_VALKEY_PASSWORD_EGRESS", "UNIFFY_VALKEY_PASSWORD_MEDIA"},
        "livekit": {"UNIFFY_LIVEKIT_API_SECRET", "UNIFFY_LIVEKIT_VALKEY_PASSWORD"},
        "postgres": {"UNIFFY_POSTGRES_MIGRATION_PASSWORD", "UNIFFY_POSTGRES_PASSWORD_API", "UNIFFY_POSTGRES_PASSWORD_CORE", "UNIFFY_POSTGRES_PASSWORD_EGRESS"},
        "storage": {f"UNIFFY_S3_SECRET_KEY_{process}" for process in ("API", "CORE", "EGRESS", "MEDIA", "MIGRATE")},
        "search": {"UNIFFY_MEILISEARCH_MASTER_KEY", "UNIFFY_MEILISEARCH_API_KEY"},
    }
    USERS = {
        "valkey": {"backend", "worker-core", "worker-egress", "worker-media", "valkey"},
        "livekit": {"backend", "worker-core", "livekit", "valkey"},
        "postgres": {"backend", "worker-core", "worker-egress", "postgres"},
        "storage": {"backend", "worker-core", "worker-egress", "worker-media", "storage"},
        "search": {"backend", "worker-core", "worker-egress", "search"},
    }

    def items(self, *args: str) -> list[dict]:
        return [i for i in yaml.safe_load_all(helm("lab", *args).stdout) if i]

    def test_values_are_long_random_and_never_shared(self) -> None:
        values = []
        for _ in range(2):
            items = self.items()
            for name, keys in self.SECRETS.items():
                secret = find(items, "Secret", f"uniffy-{name}")
                self.assertEqual(set(secret["data"]), keys)
                # Nodes cache an immutable Secret and would give new pods its old values after a new install.
                self.assertNotIn("immutable", secret)
                values += [base64.b64decode(value).decode() for value in secret["data"].values()]
        self.assertEqual(len(set(values)), 34)
        for value in values:
            self.assertRegex(value, "^([A-Za-z0-9]{48}|[0-9a-f]{64})$")

    def test_the_search_key_is_the_one_that_meilisearch_makes(self) -> None:
        secret = {name: base64.b64decode(value) for name, value in find(self.items(), "Secret", "uniffy-search")["data"].items()}
        (script,) = pods(render("lab"))["search"]["initContainers"][0]["args"]
        (key,) = [json.loads(line.split("'")[1]) for line in script.splitlines() if "--data-binary" in line]
        self.assertEqual(secret["UNIFFY_MEILISEARCH_API_KEY"].decode(), hmac.new(secret["UNIFFY_MEILISEARCH_MASTER_KEY"], key["uid"].encode(), "sha256").hexdigest())

    def test_a_new_secret_restarts_exactly_its_users(self) -> None:
        def checksums(name: str, *args: str) -> dict[str, str]:
            found = {}
            for item in self.items(*args):
                if item["kind"] in ("Deployment", "StatefulSet"):
                    annotations = item["spec"]["template"]["metadata"].get("annotations", {})
                    if value := annotations.get(f"checksum/{name}-secret"):
                        found[item["metadata"]["labels"]["app.kubernetes.io/component"]] = value
            return found

        for name, users in self.USERS.items():
            with self.subTest(name):
                first, second = checksums(name), checksums(name)
                self.assertEqual(set(first), users)
                self.assertEqual(len(set(first.values())), 1)
                self.assertNotEqual(first["backend"], second["backend"])
                self.assertEqual(checksums(name, "--set", f"{name}.existingSecret=mine"), {})

    def test_every_reference_points_at_the_right_secret(self) -> None:
        cases = (
            ((), {name: f"uniffy-{name}" for name in self.SECRETS}, set(self.SECRETS)),
            (("--set", ",".join(f"{name}.existingSecret=my-{name}" for name in self.SECRETS)), {name: f"my-{name}" for name in self.SECRETS}, set()),
        )
        for args, names, generated in cases:
            with self.subTest(args):
                items = self.items(*args)
                self.assertEqual({i["metadata"]["name"] for i in items if i["kind"] == "Secret"}, {f"uniffy-{n}" for n in generated})
                for pod in pods(items).values():
                    for container in containers(pod):
                        for env in container.get("env", []):
                            ref = env.get("valueFrom", {}).get("secretKeyRef")
                            if ref:
                                owner = next((n for n, keys in self.SECRETS.items() if ref["key"] in keys), None)
                                self.assertEqual(ref["name"], names.get(owner, "uniffy-secret"), ref["key"])

    def test_an_external_store_keeps_its_passwords_with_you(self) -> None:
        items = self.items("--set", "valkey.enabled=false,valkey.external.host=cache,postgres.enabled=false,postgres.external.host=db,storage.enabled=false,storage.external.endpoint=http://s3,search.enabled=false,search.external.url=http://search")
        self.assertEqual([i["metadata"]["name"] for i in items if i["kind"] == "Secret"], ["uniffy-livekit"])
        env = {e["name"]: e for e in pods(items)["worker-media"]["containers"][0]["env"]}
        self.assertEqual(env["UNIFFY_VALKEY_PASSWORD"]["valueFrom"]["secretKeyRef"], {"name": "uniffy-secret", "key": "UNIFFY_VALKEY_PASSWORD_MEDIA"})
        env = {e["name"]: e for e in pods(items)["backend"]["containers"][0]["env"]}
        own = {"UNIFFY_POSTGRES_PASSWORD": "UNIFFY_POSTGRES_PASSWORD_API", "UNIFFY_S3_ACCESS_KEY": "UNIFFY_S3_ACCESS_KEY_API", "UNIFFY_S3_SECRET_KEY": "UNIFFY_S3_SECRET_KEY_API", "UNIFFY_MEILISEARCH_API_KEY": "UNIFFY_MEILISEARCH_API_KEY"}
        for name, key in own.items():
            self.assertEqual(env[name]["valueFrom"]["secretKeyRef"], {"name": "uniffy-secret", "key": key})


def livekit_config(items: list[dict]) -> dict:
    env = {e["name"]: e.get("value") for e in pods(items)["livekit"]["containers"][0]["env"]}
    return yaml.safe_load(env["LIVEKIT_CONFIG"])


class Calls(unittest.TestCase):
    def items(self, value_set: str, *settings: str) -> list[dict]:
        result = helm(value_set, *(arg for setting in settings for arg in ("--set", setting)))
        self.assertEqual(result.returncode, 0, result.stderr)
        return [i for i in yaml.safe_load_all(result.stdout) if i]

    def media_service(self, items: list[dict]) -> dict[str, dict]:
        return {port["name"]: port for port in find(items, "Service", "uniffy-livekit-media")["spec"]["ports"]}

    def api_env(self, items: list[dict]) -> dict[str, str]:
        return {e["name"]: e.get("value") for e in pods(items)["backend"]["containers"][0]["env"]}

    def livekit_policy(self, items: list[dict]) -> dict:
        return find(items, "NetworkPolicy", "uniffy-livekit")["spec"]

    def test_no_livekit_without_the_flag(self) -> None:
        for name in ("minimal", "shared-logins"):
            with self.subTest(name):
                self.assertNotIn("livekit", pods(render(name)))
                self.assertNotIn("uniffy-livekit", [i["metadata"]["name"] for i in render(name)])

    def test_livekit_has_its_own_login_on_every_valkey(self) -> None:
        own = {"valkey.enabled": "false", "valkey.external.host": "cache", "valkey.external.livekitDatabase": "3"}
        cases = (
            ({}, ("uniffy-valkey:6379", 1, "livekit"), ("uniffy-livekit", "UNIFFY_LIVEKIT_VALKEY_PASSWORD")),
            (own, ("cache:6379", 3, "livekit"), ("uniffy-secret", "UNIFFY_LIVEKIT_VALKEY_PASSWORD")),
            (
                own | {"valkey.external.credentials": "shared", "valkey.external.username": "app"},
                ("cache:6379", 3, "app"),
                ("uniffy-secret", "UNIFFY_VALKEY_PASSWORD"),
            ),
        )
        for settings, server, password in cases:
            with self.subTest(settings):
                args = [arg for name, value in settings.items() for arg in ("--set", f"{name}={value}")]
                items = [i for i in yaml.safe_load_all(helm("direct-calls", *args).stdout) if i]
                redis = livekit_config(items)["redis"]
                self.assertEqual((redis["address"], redis["db"], redis["username"]), server)
                env = {e["name"]: e for e in pods(items)["livekit"]["containers"][0]["env"]}
                ref = env["REDIS_PASSWORD"]["valueFrom"]["secretKeyRef"]
                self.assertEqual((ref["name"], ref["key"]), password)

    def test_calls_need_no_address(self) -> None:
        items = self.items("minimal", *CALLS)
        self.assertEqual(self.api_env(items)["UNIFFY_LIVEKIT_TURN_URLS"], "turn:uniffy.example.com:443?transport=udp")
        port = self.media_service(items)
        self.assertEqual({name: (p["protocol"], p["port"]) for name, p in port.items()}, {"media-udp": ("UDP", 443)})
        self.assertEqual(find(items, "Service", "uniffy-livekit-media")["spec"]["type"], "LoadBalancer")
        ports = [(p["name"], p["containerPort"]) for p in pods(items)["livekit"]["containers"][0]["ports"]]
        self.assertIn(("media-udp", 3478), ports)
        self.assertNotIn("TLSRoute", [i["kind"] for i in items])

    def test_one_pod_relays_only_to_itself(self) -> None:
        turn = livekit_config(self.items("minimal", *CALLS))["turn"]
        self.assertEqual(turn, {"enabled": True, "udp_port": 3478, "allow_restricted_peer_cidrs": ["$(NODE_IP)/32"]})
        env = [e["name"] for e in pods(self.items("minimal", *CALLS))["livekit"]["containers"][0]["env"]]
        self.assertLess(env.index("NODE_IP"), env.index("LIVEKIT_CONFIG"), "Kubernetes only fills in what comes before")
        self.assertEqual(livekit_config(render("calls"))["turn"]["allow_restricted_peer_cidrs"], ["10.42.0.0/16"])

    def test_a_setting_of_yours_is_never_filled_in(self) -> None:
        text = helm("minimal", "--set", "calls.enabled=true", "--set-string", "livekit.config.region=$(UNIFFY_LIVEKIT_API_SECRET)").stdout
        self.assertIn("region: $$(UNIFFY_LIVEKIT_API_SECRET)", text)

    def test_a_relay_to_every_pod_is_named_in_the_notes(self) -> None:
        def notes(*settings: str) -> str:
            args = [arg for setting in settings for arg in ("--set", setting)]
            return subprocess.run(
                ["helm", "install", "uniffy", str(CHART), "--dry-run=client", "-f", str(VALUES / "calls.yaml"), *args],
                capture_output=True, text=True, check=True,
            ).stdout.split("NOTES:")[1]

        self.assertNotIn("reach every pod over UDP", notes())
        self.assertIn("reach every pod over UDP", notes("networkPolicy.enabled=false"))

    def test_every_way_in(self) -> None:
        items = render("calls")
        self.assertEqual(
            self.api_env(items)["UNIFFY_LIVEKIT_TURN_URLS"].split(","),
            [
                "turn:calls.example.com:443?transport=udp",
                "turn:calls.example.com:443?transport=tcp",
                "turns:turn.example.com:443?transport=tcp",
            ],
        )
        targets = {name: (p["protocol"], p["port"], p["targetPort"]) for name, p in self.media_service(items).items()}
        self.assertEqual(targets, {"media-udp": ("UDP", 443, "media-udp"), "media-tcp": ("TCP", 443, "media-tcp")})
        ports = [(p.get("protocol", "TCP"), p["containerPort"]) for p in pods(items)["livekit"]["containers"][0]["ports"]]
        self.assertEqual(len(ports), len(set(ports)), "server side apply refuses a port that is listed twice")
        ingress = self.livekit_policy(items)["ingress"]
        self.assertIn({"ports": [{"protocol": "UDP", "port": 3478}, {"protocol": "TCP", "port": 3478}]}, ingress)

    def test_only_the_api_gets_the_addresses(self) -> None:
        for component, pod in pods(render("calls")).items():
            for container in containers(pod):
                names = [env["name"] for env in container.get("env", [])]
                self.assertEqual("UNIFFY_LIVEKIT_TURN_URLS" in names, (component, container["name"]) == ("backend", "backend"))
        for name in ("full", "direct-calls", "shared-logins"):
            self.assertNotIn("UNIFFY_LIVEKIT_TURN_URLS", self.api_env(render(name)))

    def test_pods_pass_on_calls_only_to_livekit(self) -> None:
        policy = self.livekit_policy(render("calls"))
        for direction, peers in (("ingress", "from"), ("egress", "to")):
            rule = next(r for r in policy[direction] if r["ports"] == [{"protocol": "UDP", "port": 7882}])
            self.assertEqual([p["podSelector"]["matchLabels"]["app.kubernetes.io/component"] for p in rule[peers]], ["livekit"])

    def test_no_public_stun_server(self) -> None:
        # LiveKit asks one for its own address, and names one to browsers, unless it knows better.
        for name in ("calls", "full", "direct-calls"):
            with self.subTest(name):
                env = {e["name"]: e for e in pods(render(name))["livekit"]["containers"][0]["env"]}
                self.assertIn("NODE_IP", env)
        self.assertEqual(livekit_config(render("direct-calls"))["rtc"]["stun_servers"], ["203.0.113.10:3478"])
        self.assertIn("UNIFFY_TURN_URLS", self.api_env(render("full")))

    def test_stun_address_is_never_the_media_address(self) -> None:
        # Chromium drops all media from an address that it knows as a STUN server.
        for port in (443, 3478, 7882):
            with self.subTest(port):
                rtc = livekit_config(self.items("direct-calls", f"calls.media.udpPort={port}"))["rtc"]
                self.assertEqual(rtc["udp_port"], port)
                self.assertNotIn(f"203.0.113.10:{port}", rtc["stun_servers"])

    def test_low_ports_need_no_root(self) -> None:
        def sysctls(value_set: str, *settings: str) -> list[dict]:
            return pods(self.items(value_set, *settings))["livekit"]["securityContext"].get("sysctls", [])

        low = [{"name": "net.ipv4.ip_unprivileged_port_start", "value": "0"}]
        self.assertEqual(sysctls("direct-calls"), low)
        self.assertEqual(sysctls("direct-calls", "calls.media.udpPort=7882"), [])
        self.assertEqual(sysctls("direct-calls", "calls.media.udpPort=7882", "calls.media.tcpPort=443"), low)
        self.assertEqual(sysctls("calls"), [])

    def test_a_second_pod_only_where_it_can_help(self) -> None:
        one, many = {"maxSurge": 0, "maxUnavailable": 1}, {"maxSurge": 1, "maxUnavailable": 0}
        cases = (
            ("minimal", CALLS, one, 10),
            ("minimal", (*CALLS, "livekit.podCIDRs[0]=10.42.0.0/16"), many, 3600),
            ("calls", (), many, 3600),
            ("direct-calls", (), one, 10),
            ("full", (), many, 3600),
        )
        for value_set, settings, rollout, grace in cases:
            with self.subTest(value_set, settings=settings):
                items = self.items(value_set, *settings)
                self.assertEqual(find(items, "Deployment", "uniffy-livekit")["spec"]["strategy"]["rollingUpdate"], rollout)
                self.assertEqual(pods(items)["livekit"]["terminationGracePeriodSeconds"], grace)

    def test_calls_over_tls(self) -> None:
        for value_set, target in (("calls", [{"podSelector"}]), ("direct-calls", [{"namespaceSelector"}, {"ipBlock"}])):
            with self.subTest(value_set):
                items = render(value_set)
                route = find(items, "TLSRoute", "uniffy-calls")["spec"]
                self.assertEqual(route["hostnames"], ["turn.example.com"])
                self.assertEqual(route["parentRefs"], [{"name": "public", "namespace": "gateways", "sectionName": "turn"}])
                self.assertEqual(route["rules"], [{"backendRefs": [{"name": "uniffy-livekit", "port": 3478}]}])
                self.assertIn(3478, [port["port"] for port in find(items, "Service", "uniffy-livekit")["spec"]["ports"]])
                turn = livekit_config(items)["turn"]
                self.assertEqual((turn["domain"], turn["tls_port"], turn["external_tls"]), ("turn.example.com", 3478, True))
                policy = self.livekit_policy(items)
                entry = next(rule for rule in policy["ingress"] if rule["ports"] == [{"protocol": "TCP", "port": 3478}])
                self.assertEqual(entry["from"][0]["namespaceSelector"]["matchLabels"], {"kubernetes.io/metadata.name": "gateways"})
                self.assertEqual([set(peer) for peer in policy["egress"][-1]["to"]], target)

    def test_no_tls_without_a_name(self) -> None:
        text = helm("direct-calls", "--set", "calls.tls.hostname=").stdout
        for word in ("TLSRoute", "tls_port", "containerPort: 3478", "allow_restricted_peer_cidrs"):
            self.assertNotIn(word, text)

    def test_a_fixed_address(self) -> None:
        def ports(*settings: str) -> dict[str, dict]:
            return self.media_service(self.items("direct-calls", *settings))

        self.assertEqual({n: (p["protocol"], p["port"]) for n, p in ports().items()}, {"media-udp": ("UDP", 443)})
        self.assertEqual(ports("calls.media.tcpPort=443")["media-tcp"]["port"], 443)
        self.assertNotIn("nodePort", ports("calls.media.type=ClusterIP")["media-udp"])
        node_port = ports("calls.media.type=NodePort", "calls.media.udpPort=30782")["media-udp"]
        self.assertEqual((node_port["port"], node_port["nodePort"]), (30782, 30782))

    def test_node_port_by_name(self) -> None:
        items = self.items("minimal", *CALLS, "calls.media.type=NodePort", "calls.media.udpPort=30782")
        self.assertEqual(self.media_service(items)["media-udp"]["nodePort"], 30782)
        self.assertEqual(self.api_env(items)["UNIFFY_LIVEKIT_TURN_URLS"], "turn:uniffy.example.com:30782?transport=udp")

    def test_a_turn_server_reaches_a_port_that_browsers_accept(self) -> None:
        # Browsers refuse ports below 1024 on private addresses, and a pod has one.
        items = render("full")
        self.assertEqual([(p["protocol"], p["port"]) for p in self.media_service(items).values()], [("UDP", 7882)])
        rtc = livekit_config(items)["rtc"]
        self.assertEqual((rtc["udp_port"], rtc["tcp_port"]), (7882, 0))
        self.assertNotIn("turn", livekit_config(items))

    def test_route_to_an_external_livekit(self) -> None:
        items = [
            i
            for i in yaml.safe_load_all(
                helm("minimal", "--set", "calls.enabled=true,livekit.enabled=false,livekit.external.url=http://lk.media,livekit.external.apiKey=b,livekit.external.service.name=lk,livekit.external.service.namespace=media,livekit.external.service.port=80").stdout
            )
            if i
        ]
        backends = [r["backendRefs"][0] for r in find(items, "HTTPRoute", "uniffy")["spec"]["rules"]]
        self.assertIn({"name": "lk", "namespace": "media", "port": 80}, backends)
        self.assertIn({"name": "uniffy-livekit", "port": 7880}, [r["backendRefs"][0] for r in find(render("full"), "HTTPRoute", "uniffy")["spec"]["rules"]])


class Refusals(unittest.TestCase):
    CASES = (
        (("hostname=",), "Set hostname"),
        (("postgres.external.host=",), "Set postgres.external.host to your server, or postgres.enabled=true"),
        (("postgres.enabled=true",), "Set postgres.external.host or postgres.enabled, not both"),
        (("postgres.config.port=5433",), "postgres.config.port is set by the chart"),
        (("postgres.config.Port=5433",), "invalid propertyName 'Port'"),
        (("postgres.config.work_mem=1MB\nport=1",), "postgres/config/work_mem"),
        (("storage.external.endpoint=",), "Set storage.external.endpoint to your object storage, or storage.enabled=true"),
        (("storage.enabled=true",), "Set storage.external.endpoint or storage.enabled, not both"),
        (("storage.config.RUSTFS_CHECK_UPDATES=true",), "storage.config.RUSTFS_CHECK_UPDATES is set by the chart"),
        (("search.external.url=",), "Set search.external.url to your Meilisearch, or search.enabled=true"),
        (("search.enabled=true",), "Set search.external.url or search.enabled, not both"),
        (("search.config.MEILI_NO_ANALYTICS=false",), "search.config.MEILI_NO_ANALYTICS is set by the chart"),
        (("gateway.parentRef.name=",), "Set gateway.parentRef.name"),
        (("valkey.enabled=false",), "Set valkey.external.host"),
        (("valkey.config.maxmemory-policy=allkeys-lru",), "must not be an allkeys policy"),
        (("valkey.config.requirepass=x",), "valkey.config.requirepass is set by the chart"),
        ((*CALLS, "hostname=", "publicUrl=https://a.example.com", "gateway.enabled=false"), "Set calls.hostname"),
        ((*CALLS, "livekit.replicas=2"), "needs livekit.podCIDRs"),
        ((*CALLS, "livekit.replicas=null"), "needs livekit.podCIDRs"),
        ((*CALLS, "livekit.podCIDRs[0]=10.42.0.0"), "livekit/podCIDRs/0"),
        ((*CALLS, "calls.media.udpPort=500"), "Browsers refuse calls.media.udpPort=500"),
        ((*DIRECT, "calls.hostname=calls.example.com"), "Set calls.hostname or calls.media.externalIP, not both"),
        (EXTERNAL_LIVEKIT, "Set livekit.external.url"),
        ((*EXTERNAL_LIVEKIT, "livekit.external.url=http://livekit"), "Set livekit.external.apiKey"),
        (
            (*EXTERNAL_LIVEKIT, "livekit.external.url=http://livekit", "livekit.external.apiKey=uniffy"),
            "Set livekit.external.service.name",
        ),
        (("calls.enabled=true", "calls.media.externalIP=10.0.0.5"), "Browsers refuse calls.media.udpPort=443 on 10.0.0.5"),
        (("calls.enabled=true", "calls.media.externalIP=100.64.0.5"), "Browsers refuse calls.media.udpPort=443"),
        ((*DIRECT, "calls.media.udpPort=500"), "Browsers refuse calls.media.udpPort=500"),
        (("calls.enabled=true", "calls.media.externalIP=192.168.1.5", "calls.media.udpPort=7882", "calls.media.tcpPort=443"), "Browsers refuse calls.media.tcpPort=443"),
        ((*DIRECT, "calls.turn.urls[0]=turn:turn.example.com"), "Set only one way for browsers"),
        ((*CALLS, "calls.turn.urls[0]=turn:a.example.com", "calls.tls.hostname=turn.example.com"), "Set only one way for browsers"),
        ((*DIRECT, "calls.tls.hostname=uniffy.example.com"), "calls.tls.hostname must differ from hostname"),
        ((*DIRECT, "calls.tls.hostname=turn.example.com"), "Set calls.tls.sectionName"),
        ((*DIRECT, "livekit.config.rtc.stun_servers[0]=stun.example.com"), "livekit.config.rtc.stun_servers is set by the chart"),
        ((*DIRECT, "livekit.replicas=2"), "works with livekit.replicas=1 only"),
        ((*DIRECT, "livekit.replicas=null"), "works with livekit.replicas=1 only"),
        (("calls.media.externalIP=lb.example.com",), "calls/media/externalIP"),
        (
            (*DIRECT, "valkey.enabled=false", "valkey.external.host=valkey", "valkey.external.livekitDatabase=0"),
            "livekitDatabase must differ",
        ),
        (("valkey.extraUsers[0].name=livekit",), "valkey/extraUsers/0/name"),
        ((*DIRECT, "livekit.config.keys.a=b"), "livekit.config.keys is set by the chart"),
        ((*DIRECT, "livekit.config.rtc.udp_port=1"), "livekit.config.rtc.udp_port is set by the chart"),
        (("config.UNIFFY_JWT_SECRET_KEY=x",), "config.UNIFFY_JWT_SECRET_KEY is a credential"),
        (("config.UNIFFY_POSTGRES_HOST=x",), "config.UNIFFY_POSTGRES_HOST is set by the chart"),
        (("config.SMTP_HOST=x",), "config.SMTP_HOST is no setting of Uniffy"),
        (("config.ENVIRONMENT=x",), "Their names start with UNIFFY_"),
        (("workerMedia.env.UNIFFY_MASTER_KEY=x",), "workerMedia.env.UNIFFY_MASTER_KEY is a credential"),
        (
            ("configSecrets[0].name=a", "configSecrets[0].keys[0]=UNIFFY_MASTER_KEY", "configSecrets[0].processes[0]=media"),
            "UNIFFY_MASTER_KEY is already handled",
        ),
        (("gateway.enabled=false", "operatorApi.allowedCIDRs[0]=192.0.2.0/24"), "needs gateway.enabled"),
        (("backend.replica=2",), "additional properties 'replica' not allowed"),
        (("postgres.external.tls.mode=none",), "postgres/external/tls/mode"),
        (("valkey.extraUsers[0].name=uniffy-media",), "valkey/extraUsers/0/name"),
    )

    def test_wrong_values_stop_the_install(self) -> None:
        def run(case: tuple[tuple[str, ...], str]) -> subprocess.CompletedProcess[str]:
            return helm("minimal", *(arg for setting in case[0] for arg in ("--set", setting)))

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(run, self.CASES))
        for (settings, message), result in zip(self.CASES, results, strict=True):
            with self.subTest(settings):
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)


if __name__ == "__main__":
    unittest.main()
