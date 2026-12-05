import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from platformforge.environment_operator import Kubectl, KubernetesError
from platformforge.environment_store import RequestError, Store
from platformforge.environments import OWNER_ANNOTATION, manifests
from platformforge.gitops import RESOURCES, access_manifest, reconcile
from platformforge.gitops_config import CONFIG_PATH, load_config, validate_config
from platformforge.identity import Principal

REVISION = "a" * 40
CLUSTER = "cluster"
TARGET = {"service": "platform-catalog", "environment": "development", "max_pods": 4}
CONFIG = {"version": 1, "targets": [TARGET]}


class ConfigurationTests(unittest.TestCase):
    def test_configuration_rejects_unsafe_or_ambiguous_input(self):
        invalid = [
            b"{", b'{"version":1,"version":1,"targets":[]}', b"[" * 2000,
            {"version": True, "targets": [TARGET]}, {"version": 2, "targets": [TARGET]},
            {"version": 1, "targets": []}, {"version": 1, "targets": [TARGET, TARGET]},
        ]
        for change in (
            {"max_pods": 0}, {"max_pods": 6}, {"max_pods": "4"}, {"max_pods": True},
            {"service": "../escape"}, {"environment": "prod"}, {"namespace": "kube-system"},
            {"rules": [{"verbs": ["*"]}]},
        ):
            invalid.append({"version": 1, "targets": [TARGET | change]})
        for value in invalid:
            with self.subTest(value=repr(value)[:80]), self.assertRaisesRegex(ValueError, "Invalid GitOps"):
                validate_config(value if isinstance(value, bytes) else json.dumps(value).encode())

    def test_configuration_reads_only_a_regular_blob_from_the_reviewed_commit(self):
        raw = json.dumps(CONFIG).encode()
        tree = f"100644 blob {'b' * 40}\t{CONFIG_PATH}\n".encode()
        with patch("platformforge.gitops_config.git",
                   side_effect=[REVISION.encode(), tree, str(len(raw)).encode(), raw]) as git:
            revision, config = load_config(REVISION)
        self.assertEqual(revision, REVISION)
        self.assertEqual(config.targets[0].max_pods, 4)
        self.assertEqual(git.call_args_list[-1].args, ("cat-file", "blob", f"{REVISION}:{CONFIG_PATH}"))
        with patch("platformforge.gitops_config.git", return_value=REVISION.encode()) as git:
            with self.assertRaisesRegex(ValueError, "Reviewed revision"):
                load_config("b" * 40)
            git.assert_called_once()
        for entry in (b"", tree.replace(b"100644", b"120000")):
            with patch("platformforge.gitops_config.git", side_effect=[REVISION.encode(), entry]):
                with self.assertRaisesRegex(ValueError, "tracked regular file"):
                    load_config(REVISION)


class FakeCluster:
    def __init__(self, record):
        plan = manifests(record)
        self.uid = CLUSTER
        self.namespace_object = plan["namespace"]
        self.namespace_object["metadata"]["uid"] = "namespace"
        self.resources = {kind: copy.deepcopy(plan[key]) for key, (kind, _, _) in RESOURCES.items()}
        self.resources["resourcequotas"]["metadata"].update(uid="quota", resourceVersion="1")
        self.calls = []
        self.concurrent_change = False

    def cluster_uid(self):
        self.calls.append(("cluster_uid",))
        return self.uid

    def namespace(self, name):
        self.calls.append(("namespace", name))
        return copy.deepcopy(self.namespace_object)

    def run(self, verb, kind, name, namespace_flag, namespace, *args, body=None, json_output=True):
        self.calls.append((verb, kind, name, namespace))
        self.assert_target(name, namespace_flag, namespace)
        resource = self.resources.get(kind.split(".")[0])
        if verb == "get":
            return copy.deepcopy(resource)
        assert verb == "patch" and kind == "resourcequotas" and not json_output
        assert "--type=json" in args and "--patch-file=/dev/stdin" in args
        if self.concurrent_change:
            resource["metadata"]["resourceVersion"] = "2"
        for operation in body:
            _, parent, field = operation["path"].split("/")
            if operation["op"] == "test":
                if resource[parent][field] != operation["value"]:
                    raise KubernetesError("kubectl patch failed")
            else:
                assert operation["op"] == "add" and (parent, field) == ("spec", "hard")
                resource[parent][field] = operation["value"]

    def assert_target(self, name, namespace_flag, namespace):
        assert (name, namespace_flag, namespace) == ("platformforge", "-n", self.namespace_object["metadata"]["name"])


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.store = Store(Path(directory) / "requests.db")
        self.store.initialize()
        with self.store.transaction(write=True) as db:
            record = self.store.submit(db, service="platform-catalog", owner="platform",
                                       environment="development", actor="dev", key="gitops")
            self.request_id = record["id"]
            self.store.approve(db, record, "reviewer", production=False)
            db.execute("UPDATE requests SET cluster_uid = ?, namespace_uid = ? WHERE id = ?",
                       (CLUSTER, "namespace", self.request_id))
            self.record = self.store.transition(db, self.request_id, "bootstrap", "provisioned")
        self.actor = self.principal("operator", "platform")
        self.client = FakeCluster(self.record)
        config = validate_config(json.dumps(CONFIG).encode())
        self.load = self.enterContext(patch("platformforge.gitops.load_config", return_value=(REVISION, config)))

    def principal(self, role, team):
        return Principal(id="local-actor", role=role, teams=(team,), token_sha256="0" * 64)

    def reconcile(self, **kwargs):
        options = {"cluster_uid": CLUSTER, "expected_revision": REVISION} | kwargs
        return reconcile(self.store, self.client, self.request_id, self.actor, **options)

    def audit(self):
        with self.store.transaction() as db:
            return [(row["actor"], json.loads(row["details"])) for row in db.execute(
                "SELECT actor, details FROM audit WHERE action = 'gitops_reconciliation' ORDER BY sequence"
            )]

    def test_preview_drift_apply_and_noop_preserve_other_quota_constraints(self):
        quota = self.client.resources["resourcequotas"]["spec"]["hard"]
        quota["services"] = "2"
        preview = self.reconcile()
        self.assertEqual(preview["outcome"], "drift")
        self.assertEqual(preview["desired_quota"]["pods"], "4")
        self.assertEqual(quota["pods"], "5")
        self.assert_not_patched()

        self.assertEqual(self.reconcile(execute=True)["outcome"], "applied")
        self.assertEqual(self.client.resources["resourcequotas"]["spec"]["hard"]["services"], "2")
        self.assertEqual(self.client.resources["resourcequotas"]["spec"]["hard"]["pods"], "4")
        self.assertEqual(self.reconcile(execute=True)["outcome"], "noop")
        self.assertEqual(sum(call[0] == "patch" for call in self.client.calls), 1)
        self.assertEqual([details["outcome"] for _, details in self.audit()],
                         ["drift", "started", "applied", "noop"])
        self.assertTrue(all(actor == self.actor.id and details["revision"] == REVISION
                            for actor, details in self.audit()))

    def test_rejects_wrong_cluster_and_cross_team_or_unprivileged_operators(self):
        with self.assertRaisesRegex(RequestError, "bound to a different cluster"):
            self.reconcile(cluster_uid="wrong", execute=True)
        self.assertEqual(self.client.calls, [])
        self.client.uid = "wrong"
        with self.assertRaisesRegex(KubernetesError, "Cluster UID"):
            self.reconcile(execute=True)
        self.assertEqual(self.client.calls, [("cluster_uid",)])
        for role, team, status in (("approver", "platform", 403), ("operator", "operations", 404)):
            self.client.calls.clear()
            self.actor = self.principal(role, team)
            with self.assertRaises(RequestError) as error:
                self.reconcile(execute=True)
            self.assertEqual(error.exception.status, status)
            self.assertEqual(self.client.calls, [])
        self.assertEqual(len(self.audit()), 2)

    def test_rejects_missing_revision_malformed_configuration_and_pending_requests(self):
        with self.assertRaisesRegex(RequestError, "reviewed Git revision"):
            self.reconcile(execute=True, expected_revision=None)
        self.load.side_effect = ValueError("Invalid GitOps configuration")
        with self.assertRaisesRegex(ValueError, "Invalid GitOps configuration"):
            self.reconcile(execute=True)
        with self.store.transaction(write=True) as db:
            self.store.transition(db, self.request_id, "bootstrap", "pending")
        with self.assertRaisesRegex(RequestError, "requires a provisioned request"):
            self.reconcile(execute=True)
        self.assertEqual(self.client.calls, [])

    def test_rejects_production_mutation_by_default(self):
        with self.store.transaction(write=True) as db:
            db.execute("UPDATE requests SET environment = 'production' WHERE id = ?", (self.request_id,))
        with self.assertRaisesRegex(RequestError, "Production provisioning is disabled"):
            self.reconcile(execute=True)
        self.assertEqual(self.client.calls, [])

    def test_rejects_missing_foreign_terminating_or_recreated_namespace(self):
        original = self.client.namespace_object
        for field, change in (
            (OWNER_ANNOTATION, "other"), ("uid", "new"), ("deletionTimestamp", "now"), ("labels", {}),
        ):
            with self.subTest(field=field):
                self.client.namespace_object = copy.deepcopy(original)
                metadata = self.client.namespace_object["metadata"]
                if field == OWNER_ANNOTATION:
                    metadata["annotations"][field] = change
                else:
                    metadata[field] = change
                with self.assertRaises(KubernetesError):
                    self.reconcile(execute=True)
        self.client.namespace_object = None
        with self.assertRaisesRegex(KubernetesError, "namespace is missing"):
            self.reconcile(execute=True)
        self.assert_not_patched()

    def test_protected_drift_and_missing_quota_block_mutation(self):
        resources = self.client.resources
        resources["roles"]["rules"] = []
        self.assertEqual(self.reconcile(execute=True)["blocked"],
                         [{"resource": "role", "reason": "protected configuration drift"}])
        resources["roles"] = manifests(self.record)["role"]
        resources["resourcequotas"]["metadata"]["annotations"][OWNER_ANNOTATION] = "other"
        self.assertEqual(self.reconcile(execute=True)["blocked"],
                         [{"resource": "quota", "reason": "ownership mismatch"}])
        del resources["resourcequotas"]
        self.assertEqual(self.reconcile(execute=True)["blocked"], [{"resource": "quota", "reason": "missing"}])
        self.assert_not_patched()

    def test_concurrent_quota_change_fails_the_patch_and_records_failure(self):
        self.client.concurrent_change = True
        with self.assertRaisesRegex(KubernetesError, "patch failed"):
            self.reconcile(execute=True)
        self.assertEqual(self.client.resources["resourcequotas"]["spec"]["hard"]["pods"], "5")
        self.assertEqual([details["outcome"] for _, details in self.audit()], ["started", "failed"])

    def test_kubernetes_permissions_are_bound_to_named_resources_in_one_namespace(self):
        with self.assertRaisesRegex(ValueError, "non-system"):
            access_manifest(self.record, "system:admin")
        cluster, cluster_binding, role, binding = access_manifest(self.record, "dev-operator")["items"]
        namespace = self.record["namespace"]
        self.assertEqual(cluster["rules"], [{
            "apiGroups": [""], "resources": ["namespaces"], "verbs": ["get"],
            "resourceNames": ["kube-system", namespace],
        }])
        self.assertEqual(role["metadata"]["namespace"], namespace)
        self.assertEqual(binding["metadata"]["namespace"], namespace)
        self.assertCountEqual([rule["resources"] for rule in role["rules"]],
                              [["resourcequotas"], ["limitranges"], ["serviceaccounts"], ["roles"], ["rolebindings"]])
        for rule in role["rules"]:
            self.assertEqual(rule["resourceNames"], ["platformforge"])
            self.assertEqual(rule["verbs"], ["get", "patch"] if rule["resources"] == ["resourcequotas"] else ["get"])
        for reference, bound_role in ((cluster_binding, cluster), (binding, role)):
            self.assertEqual(reference["subjects"], [{
                "apiGroup": "rbac.authorization.k8s.io", "kind": "User", "name": "dev-operator",
            }])
            self.assertEqual(reference["roleRef"]["name"], bound_role["metadata"]["name"])
        with self.assertRaisesRegex(ValueError, "explicit Kubernetes context"):
            Kubectl("")

    def assert_not_patched(self):
        self.assertFalse(any(call[0] == "patch" for call in self.client.calls))
