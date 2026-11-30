# __main__.py - pulumi program: the triage api + frontend on GKE Autopilot, scaling to zero.
# the newest images in Artifact Registry (<service>:latest, built + pushed by ci.yml on the integrate
# branch), the same cloud sql db + service account as cloud run. a push to the deploy branch runs
# this program in github actions (.github/workflows/deploy.yml).
#
#   browser -> edge (nginx, LoadBalancer = the public IP)
#                -> keda http interceptor -> frontend pods (0..N)   /...
#                -> keda http interceptor -> api pods (0..N)        /api/... (prefix stripped)
#
# KEDA's http add-on counts requests per Host header. no traffic for scaledownSeconds -> the
# deployment goes to 0 pods; the next request is held by the interceptor while a pod starts
# (cold start: ~30 s, up to ~3 min if autopilot has to add a node), then forwarded.
# the api pod runs the cloud sql auth proxy as a sidecar (GKE has no built-in cloud sql
# connector like cloud run) and logs in as triage-service-acc through workload identity.
# run from deploy/: pulumi up   (setup: README -> Deploying to Kubernetes)
import pulumi
import pulumi_gcp as gcp
import pulumi_kubernetes as k8s

cfg = pulumi.Config()
project = pulumi.Config("gcp").require("project")
region = pulumi.Config("gcp").require("region")

SQL_CONN = f"{project}:us-east1:trial-matcher-postgres"
GSA = f"triage-service-acc@{project}.iam.gserviceaccount.com"
KSA = "triage-api"  # kubernetes service account the api pods run as, linked to GSA
SCALEDOWN_S = cfg.get_int("scaledownSeconds") or 300
MAX_REPLICAS = cfg.get_int("maxReplicas") or 3

KEDA_VERSION = "2.21.0"
KEDA_HTTP_VERSION = "0.16.0"
KEDA_REPO = k8s.helm.v3.RepositoryOptsArgs(repo="https://kedacore.github.io/charts")
# the http add-on's request router, named after its chart: <chart>-interceptor-proxy in ns keda
INTERCEPTOR = "http://keda-add-ons-http-interceptor-proxy.keda.svc.cluster.local:8080"
API_HOST, FRONTEND_HOST = "triage-api", "triage-frontend"  # Host headers keda routes on


def newest_image(service):
    # the image to deploy: whatever <service>:latest points to in artifact registry (ci.yml's push
    # job moves latest on every integrate build), or a pinned commit tag to roll back
    # (pulumi config set apiTag <sha>). -> (image by digest, version = its commit tag).
    # by digest, not by tag: a new build changes the spec, so kubernetes rolls out new pods
    tag = cfg.get(f"{service}Tag") or "latest"
    image = gcp.artifactregistry.get_docker_image_output(
        project=project, location="us-central1", repository_id="triage-artifact-repo",
        image_name=f"{service}:{tag}")
    version = image.tags.apply(lambda tags: next((t for t in tags if t != "latest"), tag))
    return image.self_link, version


API_IMAGE, API_VERSION = newest_image("api")
FRONTEND_IMAGE, FRONTEND_VERSION = newest_image("frontend")


# ---------- GCP: cluster + permissions ----------

cluster = gcp.container.Cluster(
    "triage-cluster",
    name="triage-cluster",
    location=region,
    enable_autopilot=True,  # google manages the nodes; workload identity is on by default
    deletion_protection=False,  # so `pulumi destroy` can remove it
)

# autopilot nodes pull images as the project's default compute service account, which can't
# read the registry by default (-> ImagePullBackOff, 403)
project_number = gcp.organizations.get_project(project_id=project).number
gcp.artifactregistry.RepositoryIamMember(
    "nodes-pull-images",
    project=project,
    location="us-central1",
    repository="triage-artifact-repo",
    role="roles/artifactregistry.reader",
    member=f"serviceAccount:{project_number}-compute@developer.gserviceaccount.com",
)

# workload identity: pods running as KSA may act as GSA (cloud sql client, vertex ai user).
# the <project>.svc.id.goog pool only exists once a cluster does -> depends_on
gcp.serviceaccount.IAMMember(
    "api-workload-identity",
    service_account_id=f"projects/{project}/serviceAccounts/{GSA}",
    role="roles/iam.workloadIdentityUser",
    member=f"serviceAccount:{project}.svc.id.goog[default/{KSA}]",
    opts=pulumi.ResourceOptions(depends_on=[cluster]),
)

# the db password, read from secret manager (same secret cloud run uses). pulumi keeps it
# encrypted in its state
db_password = pulumi.Output.secret(
    gcp.secretmanager.get_secret_version_output(secret="DB_PASSWORD", project=project).secret_data)


# ---------- kubernetes provider: talks to the new cluster as whoever runs pulumi ----------
# w a short-lived access token from the google provider (your gcloud login locally, triage-deploy
# in github actions), not the gke-gcloud-auth-plugin: pulumi starts one plugin process per
# resource in parallel, and those can collide on gcloud's token store ("exit code 1" in ci).
# the token lasts ~1 h, far longer than a deploy, and is kept encrypted in the state

access_token = pulumi.Output.secret(gcp.organizations.get_client_config_output().access_token)


def make_kubeconfig(args):
    name, endpoint, ca, token = args
    return f"""apiVersion: v1
kind: Config
clusters:
- name: {name}
  cluster:
    server: https://{endpoint}
    certificate-authority-data: {ca}
contexts:
- name: {name}
  context: {{cluster: {name}, user: {name}}}
current-context: {name}
users:
- name: {name}
  user:
    token: {token}
"""


kubeconfig = pulumi.Output.all(cluster.name, cluster.endpoint,
                               cluster.master_auth.cluster_ca_certificate, access_token).apply(make_kubeconfig)
provider = k8s.Provider("gke", kubeconfig=kubeconfig)
on_gke = pulumi.ResourceOptions(provider=provider)


# ---------- KEDA + its http add-on (helm charts) ----------

keda = k8s.helm.v3.Release(
    "keda",
    name="keda",
    chart="keda",
    version=KEDA_VERSION,
    repository_opts=KEDA_REPO,
    namespace="keda",
    create_namespace=True,
    opts=on_gke,
)

keda_http = k8s.helm.v3.Release(
    "keda-add-ons-http",
    name="keda-add-ons-http",
    chart="keda-add-ons-http",
    version=KEDA_HTTP_VERSION,
    repository_opts=KEDA_REPO,
    namespace="keda",
    values={
        # these run all the time (they're what wakes the app up), so keep them small:
        # the chart defaults are 3 interceptors + 3 scalers at 250m cpu each
        "interceptor": {
            "replicas": {"min": 1, "max": 3},
            "resources": {"requests": {"cpu": "100m", "memory": "64Mi"}},
            # a match takes 60-90 s before the api sends any response headers
            "responseHeaderTimeout": "600s",
            # how long a request is held while a pod starts from zero (autopilot may add a node)
            "readinessTimeout": "300s",
        },
        "scaler": {"replicas": 1, "resources": {"requests": {"cpu": "100m", "memory": "64Mi"}}},
        "operator": {"resources": {"requests": {"cpu": "100m", "memory": "64Mi"}}},
    },
    opts=pulumi.ResourceOptions(provider=provider, depends_on=[keda]),
)


# ---------- api: deployment (+ cloud sql proxy sidecar) and its internal service ----------

api_labels = {"app": "triage-api"}

ksa = k8s.core.v1.ServiceAccount(
    "triage-api-sa",
    metadata={"name": KSA, "annotations": {"iam.gke.io/gcp-service-account": GSA}},
    opts=on_gke,
)

db_secret = k8s.core.v1.Secret(
    "db-password",
    metadata={"name": "db-password"},
    string_data={"DB_PASSWORD": db_password},
    opts=on_gke,
)

api_config = k8s.core.v1.ConfigMap(
    "triage-api-config",
    metadata={"name": "triage-api-config"},
    data={
        "DB_HOST": "127.0.0.1",  # the proxy sidecar, same pod
        "DB_PORT": "5432",
        "DB_USER": "postgres",
        "DB_NAME": "trials",
        "GCP_PROJECT": project,
        "VERTEX_LOCATION": "global",
        "LLM_MODEL": "Qwen/Qwen2.5-1.5B-Instruct+lora_n1500",
        "LLM_PROMPT_VERSION": "v4",
    },
    opts=on_gke,
)

api = k8s.apps.v1.Deployment(
    "triage-api",
    metadata={"name": "triage-api"},
    spec={
        # no `replicas`: KEDA owns the pod count (0..N), so `pulumi up` doesn't reset it
        "selector": {"match_labels": api_labels},
        "template": {
            "metadata": {"labels": {**api_labels, "app.kubernetes.io/version": API_VERSION}},
            "spec": {
                "service_account_name": KSA,
                "init_containers": [{
                    # native sidecar (restart_policy Always): starts before the api, runs alongside
                    "name": "cloud-sql-proxy",
                    "image": "gcr.io/cloud-sql-connectors/cloud-sql-proxy:2-alpine",
                    "restart_policy": "Always",
                    "args": ["--port=5432", "--structured-logs", SQL_CONN],
                    "resources": {"requests": {"cpu": "100m", "memory": "128Mi"}},
                }],
                "containers": [{
                    "name": "api",
                    "image": API_IMAGE,
                    "ports": [{"container_port": 8000}],
                    "env_from": [{"config_map_ref": {"name": api_config.metadata.name}},
                                 {"secret_ref": {"name": db_secret.metadata.name}}],
                    "env": [{"name": "APP_VERSION", "value": API_VERSION}],  # commit tag of the image
                    "resources": {"requests": {"cpu": "500m", "memory": "1Gi"}},
                    # /health checks the db + gcp login -> not ready (no traffic) while cloud sql is off
                    "readiness_probe": {"http_get": {"path": "/health", "port": 8000},
                                        "period_seconds": 10, "timeout_seconds": 10},
                    "liveness_probe": {"http_get": {"path": "/", "port": 8000}, "period_seconds": 30},
                }],
            },
        },
    },
    opts=pulumi.ResourceOptions(provider=provider, depends_on=[ksa]),
)

api_svc = k8s.core.v1.Service(
    "triage-api-svc",
    metadata={"name": "triage-api"},
    spec={"selector": api_labels, "ports": [{"port": 8000, "target_port": 8000}]},
    opts=on_gke,
)


# ---------- frontend: deployment and its internal service ----------

frontend_labels = {"app": "triage-frontend"}

frontend = k8s.apps.v1.Deployment(
    "triage-frontend",
    metadata={"name": "triage-frontend"},
    spec={
        "selector": {"match_labels": frontend_labels},
        "template": {
            "metadata": {"labels": {**frontend_labels, "app.kubernetes.io/version": FRONTEND_VERSION}},
            "spec": {
                "containers": [{
                    "name": "frontend",
                    "image": FRONTEND_IMAGE,
                    "ports": [{"container_port": 3000}],
                    # not used for browser traffic (the edge sends /api/... straight to the api),
                    # but vite needs a valid target to start its proxy
                    "env": [{"name": "API_URL", "value": "http://triage-api:8000"},
                            {"name": "APP_VERSION", "value": FRONTEND_VERSION}],
                    "resources": {"requests": {"cpu": "250m", "memory": "1Gi"}},
                    # ready once vite listens, so the interceptor doesn't forward too early
                    "readiness_probe": {"tcp_socket": {"port": 3000}, "period_seconds": 2},
                }],
            },
        },
    },
    opts=on_gke,
)

frontend_svc = k8s.core.v1.Service(
    "triage-frontend-svc",
    metadata={"name": "triage-frontend"},
    spec={"selector": frontend_labels, "ports": [{"port": 3000, "target_port": 3000}]},
    opts=on_gke,
)


# ---------- scale to zero: one HTTPScaledObject per deployment ----------

def scaled_object(name, host, deployment, service, port, concurrency):
    # requests w Host: <host> -> <service>:<port>; scales <deployment> between 0 and MAX_REPLICAS,
    # adding a pod per <concurrency> requests in flight
    return k8s.apiextensions.CustomResource(
        f"{name}-scaler",
        api_version="http.keda.sh/v1alpha1",
        kind="HTTPScaledObject",
        metadata={"name": name},
        spec={
            "hosts": [host],
            "scaleTargetRef": {"name": deployment.metadata.name, "kind": "Deployment",
                               "apiVersion": "apps/v1", "service": service.metadata.name, "port": port},
            "replicas": {"min": 0, "max": MAX_REPLICAS},
            "scaledownPeriod": SCALEDOWN_S,
            "scalingMetric": {"concurrency": {"targetValue": concurrency}},
        },
        opts=pulumi.ResourceOptions(provider=provider, depends_on=[keda_http]),
    )


scaled_object("triage-api", API_HOST, api, api_svc, 8000, concurrency=2)  # matches are long + heavy
scaled_object("triage-frontend", FRONTEND_HOST, frontend, frontend_svc, 3000, concurrency=20)


# ---------- edge: the public entry point ----------
# a tiny always-on nginx behind a LoadBalancer (plain L4, so no HTTP timeout cuts off long
# matches). it sets the Host header keda routes on and sends everything to the interceptor

NGINX_CONF = f"""
map $http_upgrade $connection_upgrade {{
    default upgrade;
    ''      '';
}}
server {{
    listen 80;
    proxy_http_version 1.1;
    proxy_read_timeout 600s;   # a match takes 60-90 s, a cold start up to a few minutes on top
    proxy_send_timeout 600s;
    client_max_body_size 5m;

    location /api/ {{
        proxy_pass {INTERCEPTOR}/;   # trailing / strips the /api prefix, like vite's proxy
        proxy_set_header Host {API_HOST};
    }}
    location / {{
        proxy_pass {INTERCEPTOR};
        proxy_set_header Host {FRONTEND_HOST};
        proxy_set_header Upgrade $http_upgrade;   # vite's websocket
        proxy_set_header Connection $connection_upgrade;
    }}
}}
"""

edge_labels = {"app": "triage-edge"}

edge_conf = k8s.core.v1.ConfigMap(
    "triage-edge-conf",
    metadata={"name": "triage-edge-conf"},
    data={"default.conf": NGINX_CONF},
    opts=on_gke,
)

k8s.apps.v1.Deployment(
    "triage-edge",
    metadata={"name": "triage-edge"},
    spec={
        "replicas": 1,
        "selector": {"match_labels": edge_labels},
        "template": {
            "metadata": {"labels": edge_labels,
                         # restart nginx when its config changes
                         "annotations": {"triage/conf": edge_conf.metadata.resource_version}},
            "spec": {
                "containers": [{
                    "name": "nginx",
                    "image": "nginx:1.27-alpine",
                    "ports": [{"container_port": 80}],
                    "volume_mounts": [{"name": "conf", "mount_path": "/etc/nginx/conf.d"}],
                    "resources": {"requests": {"cpu": "50m", "memory": "64Mi"}},
                }],
                "volumes": [{"name": "conf", "config_map": {"name": edge_conf.metadata.name}}],
            },
        },
    },
    opts=pulumi.ResourceOptions(provider=provider, depends_on=[keda_http]),
)

edge_svc = k8s.core.v1.Service(
    "triage-edge-svc",
    metadata={"name": "triage-edge"},
    spec={"type": "LoadBalancer", "selector": edge_labels, "ports": [{"port": 80, "target_port": 80}]},
    opts=on_gke,
)


# ---------- outputs (pulumi stack output) ----------

pulumi.export("url", edge_svc.status.load_balancer.ingress[0].ip.apply(lambda ip: f"http://{ip}"))
pulumi.export("api_version", API_VERSION)  # the commit tags now deployed
pulumi.export("frontend_version", FRONTEND_VERSION)
pulumi.export("api_image", API_IMAGE)
pulumi.export("frontend_image", FRONTEND_IMAGE)
pulumi.export("cluster", cluster.name)
pulumi.export("kubectl_login", pulumi.Output.concat(
    "gcloud container clusters get-credentials ", cluster.name, f" --region={region} --project={project}"))
