# __main__.py - pulumi program: the triage api + frontend on GKE Autopilot, scaling to zero.
# the newest images in Artifact Registry (<service>:latest, built + pushed by ci.yml on the integrate
# branch), the same cloud sql db + service account as cloud run. a push to the deploy branch runs
# this program in github actions (.github/workflows/deploy.yml).
#
#   browser -https-> gateway (google load balancer: static IP, managed certificate, TLS 1.2+)
#                -> edge (nginx, internal service)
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
    # lets Gateway objects create google load balancers (the https entry point, bottom of the file)
    gateway_api_config={"channel": "CHANNEL_STANDARD"},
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
                    # the production image: nginx serving the built files (src/frontend/Dockerfile
                    # "prod" stage) - never the vite dev server, which was exploited here in Dec 2026
                    # to run a crypto miner. no API_URL: the edge sends /api/... straight to the api,
                    # so the frontend needs no proxy (and no network access at all, see below)
                    "env": [{"name": "APP_VERSION", "value": FRONTEND_VERSION},
                            # firebase web config for the login page (src/firebase.js) - not secret,
                            # every browser gets it. from Pulumi.dev.yaml (triage:firebase*)
                            {"name": "VITE_FIREBASE_API_KEY", "value": cfg.require("firebaseApiKey")},
                            {"name": "VITE_FIREBASE_AUTH_DOMAIN", "value": f"{project}.firebaseapp.com"},
                            {"name": "VITE_FIREBASE_PROJECT_ID", "value": project}],
                    "resources": {"requests": {"cpu": "250m", "memory": "1Gi"}},
                    # ready once nginx listens, so the interceptor doesn't forward too early
                    "readiness_probe": {"tcp_socket": {"port": 3000}, "period_seconds": 2},
                    # least privilege: non-root (the image runs as uid 101), no privilege escalation,
                    # no linux capabilities
                    "security_context": {
                        "run_as_non_root": True,
                        "allow_privilege_escalation": False,
                        "capabilities": {"drop": ["ALL"]},
                    },
                }],
                # no kubernetes api token in the pod: the frontend never talks to the cluster
                "automount_service_account_token": False,
            },
        },
    },
    opts=on_gke,
)

# no outgoing traffic from frontend pods at all: they only answer requests (static files). if one
# were compromised again it couldn't download anything or reach a mining pool (GKE Autopilot's
# dataplane v2 enforces NetworkPolicies). incoming requests from the interceptor are unaffected
k8s.networking.v1.NetworkPolicy(
    "triage-frontend-no-egress",
    metadata={"name": "triage-frontend-no-egress"},
    spec={"pod_selector": {"match_labels": frontend_labels}, "policy_types": ["Egress"], "egress": []},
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


# ---------- edge: nginx in front of keda ----------
# a tiny always-on nginx behind the https gateway (below). it sets the Host header keda routes on
# and sends everything to the interceptor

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

    # the gateway's health check: answered by nginx itself, so checks never wake the scaled-to-zero
    # frontend / api (see HealthCheckPolicy below)
    location = /healthz {{
        access_log off;
        return 200 "ok";
    }}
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

# internal only (ClusterIP): the gateway is the public entry point now
edge_svc = k8s.core.v1.Service(
    "triage-edge-svc",
    metadata={"name": "triage-edge"},
    spec={"type": "ClusterIP", "selector": edge_labels, "ports": [{"port": 80, "target_port": 80}]},
    opts=on_gke,
)


# ---------- https entry point: gke gateway api (like the course's cheese-app tutorial) ----------
# a google global load balancer w a static IP, a google-managed certificate for the domain, TLS 1.2+
# only, and http -> https redirect. the tutorial's gateway serves plain http; this adds the https
# listener, certificate, ssl policy and redirect.
#   browser -https-> gateway -> edge (nginx) -> keda -> frontend / api
# the certificate takes ~15-60 min to become ACTIVE after the first deploy; until then https fails:
#   gcloud compute ssl-certificates describe triage-cert --global --format="value(managed.status)"

# a public IP that stays the same across deploys
gateway_ip = gcp.compute.GlobalAddress("triage-gateway-ip", name="triage-gateway-ip")

# domain: sslip.io answers <anything>-<ip w dashes>.sslip.io w that ip, so no dns setup is needed.
# a certificate needs a name, not a bare ip. for a real domain, point its A record at gateway_ip
# and put it here (pulumi config set domain triage.example.org)
domain = cfg.get("domain") or gateway_ip.address.apply(lambda ip: f"triage-{ip.replace('.', '-')}.sslip.io")

cert = gcp.compute.ManagedSslCertificate("triage-cert", name="triage-cert", managed={"domains": [domain]})

# TLS 1.2 + 1.3 only (MODERN = strong ciphers; 1.3 is always on), refuses 1.0 / 1.1
ssl_policy = gcp.compute.SSLPolicy("triage-tls", name="triage-tls", min_tls_version="TLS_1_2", profile="MODERN")

GATEWAY = "triage-gateway"
gateway = k8s.apiextensions.CustomResource(
    "triage-gateway",
    api_version="gateway.networking.k8s.io/v1",
    kind="Gateway",
    metadata={"name": GATEWAY},
    spec={
        "gatewayClassName": "gke-l7-global-external-managed",
        "addresses": [{"type": "NamedAddress", "value": gateway_ip.name}],
        "listeners": [
            {"name": "http", "protocol": "HTTP", "port": 80},  # only redirects to https
            {"name": "https", "protocol": "HTTPS", "port": 443,
             "tls": {"mode": "Terminate", "options": {"networking.gke.io/pre-shared-certs": cert.name}}},
        ],
    },
    opts=pulumi.ResourceOptions(provider=provider, depends_on=[cluster]),
)
on_gateway = pulumi.ResourceOptions(provider=provider, depends_on=[gateway])

# https -> the edge (nginx), which forwards to the frontend or the api
k8s.apiextensions.CustomResource(
    "triage-route",
    api_version="gateway.networking.k8s.io/v1",
    kind="HTTPRoute",
    metadata={"name": "triage-route"},
    spec={"parentRefs": [{"name": GATEWAY, "sectionName": "https"}],
          "rules": [{"backendRefs": [{"name": "triage-edge", "port": 80}]}]},
    opts=on_gateway,
)

# http -> 301 to the same address on https
k8s.apiextensions.CustomResource(
    "triage-redirect",
    api_version="gateway.networking.k8s.io/v1",
    kind="HTTPRoute",
    metadata={"name": "triage-redirect"},
    spec={"parentRefs": [{"name": GATEWAY, "sectionName": "http"}],
          "rules": [{"filters": [{"type": "RequestRedirect",
                                  "requestRedirect": {"scheme": "https", "statusCode": 301}}]}]},
    opts=on_gateway,
)

# the ssl policy (TLS 1.2+) on the gateway's load balancer
k8s.apiextensions.CustomResource(
    "triage-gateway-policy",
    api_version="networking.gke.io/v1",
    kind="GCPGatewayPolicy",
    metadata={"name": "triage-gateway-policy"},
    spec={"default": {"sslPolicy": ssl_policy.name},
          "targetRef": {"group": "gateway.networking.k8s.io", "kind": "Gateway", "name": GATEWAY}},
    opts=on_gateway,
)

edge_target = {"group": "", "kind": "Service", "name": "triage-edge"}
on_edge = pulumi.ResourceOptions(provider=provider, depends_on=[edge_svc])

# the load balancer's default 30 s timeout would cut off a match (60-90 s, + a cold start):
# same 600 s as nginx's proxy_read_timeout
k8s.apiextensions.CustomResource(
    "triage-backend-policy",
    api_version="networking.gke.io/v1",
    kind="GCPBackendPolicy",
    metadata={"name": "triage-backend-policy"},
    spec={"default": {"timeoutSec": 600}, "targetRef": edge_target},
    opts=on_edge,
)

# health checks hit nginx's own /healthz, so they don't keep the frontend / api awake
k8s.apiextensions.CustomResource(
    "triage-healthcheck",
    api_version="networking.gke.io/v1",
    kind="HealthCheckPolicy",
    metadata={"name": "triage-healthcheck"},
    spec={"default": {"config": {"type": "HTTP", "httpHealthCheck": {"requestPath": "/healthz", "port": 80}}},
          "targetRef": edge_target},
    opts=on_edge,
)


# ---------- outputs (pulumi stack output) ----------

pulumi.export("url", pulumi.Output.concat("https://", domain))
pulumi.export("domain", domain)  # also add this to firebase: authentication -> settings -> authorized domains
pulumi.export("gateway_ip", gateway_ip.address)
pulumi.export("api_version", API_VERSION)  # the commit tags now deployed
pulumi.export("frontend_version", FRONTEND_VERSION)
pulumi.export("api_image", API_IMAGE)
pulumi.export("frontend_image", FRONTEND_IMAGE)
pulumi.export("cluster", cluster.name)
pulumi.export("kubectl_login", pulumi.Output.concat(
    "gcloud container clusters get-credentials ", cluster.name, f" --region={region} --project={project}"))
