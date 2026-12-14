# Deploying to Kubernetes (GKE + Pulumi)

The same `api` and `frontend` images also run on **GKE Autopilot**, managed by the **Pulumi** project in `deploy/` (Python). One `pulumi up` creates everything below, and `pulumi destroy` removes it. Both pods **scale to zero** after 5 minutes without requests and start again on the next one.

```
browser ─https─► Gateway (Google load balancer: static IP, managed cert, TLS 1.2+; http → https)
                   └─► triage-edge (nginx, internal, always on)
                         ├─ /api/...  ─► KEDA HTTP interceptor ─► triage-api pods (0..3)  + Cloud SQL proxy sidecar ─► Cloud SQL
                         └─ /...      ─► KEDA HTTP interceptor ─► triage-frontend pods (0..3)
```

What `deploy/__main__.py` creates:

| Resource | What it does |
|---|---|
| GKE Autopilot cluster `triage-cluster` (`us-east1`) | Google manages the nodes; Workload Identity is on by default |
| IAM: Artifact Registry Reader for the nodes' service account | Lets the nodes pull the images (without it: `ImagePullBackOff`, 403) |
| IAM: Workload Identity link | Pods running as the Kubernetes service account `triage-api` act as `triage-service-acc` (Cloud SQL Client, Vertex AI User). No key file |
| Secret `db-password` | Copied from the `DB_PASSWORD` secret in Secret Manager (kept encrypted in Pulumi's state) |
| `triage-api` Deployment + Service | The API image, with the **Cloud SQL Auth Proxy as a sidecar** (GKE has no built-in Cloud SQL connector like Cloud Run). `DB_HOST=127.0.0.1` |
| `triage-frontend` Deployment + Service | The frontend's production image (nginx + built files). Non-root, no privilege escalation, all Linux capabilities dropped, no Kubernetes service-account token |
| NetworkPolicy `triage-frontend-no-egress` | Blocks **all outgoing traffic** from the frontend pods. They only answer requests, so even if one were hacked it couldn't download anything or reach the internet |
| KEDA + KEDA HTTP add-on (Helm charts `keda` 2.21.0, `keda-add-ons-http` 0.16.0) | Scale to zero: the interceptor counts requests per app, holds a request while a pod starts from zero, then forwards it |
| `HTTPScaledObject` per app | 0 to `maxReplicas` pods; a new API pod per 2 requests in flight, a new frontend pod per 20 |
| `triage-edge` (nginx) + internal Service | Sends `/api/...` (prefix stripped) and everything else to the interceptor, with the Host header KEDA routes on. Answers the load balancer's health check at `/healthz` itself, so checks don't wake the app |
| **HTTPS** (Gateway API, like the course's GKE tutorial): `GlobalAddress` `triage-gateway-ip`, `ManagedSslCertificate` `triage-cert`, `SSLPolicy` `triage-tls`, `Gateway` + 2 `HTTPRoute`s, `GCPGatewayPolicy`, `GCPBackendPolicy`, `HealthCheckPolicy` | The public entry point: `https://triage-<ip with dashes>.sslip.io` (sslip.io needs no DNS setup; set `triage:domain` for a real domain). TLS 1.2/1.3 only, `http://` redirects to `https://`, 600 s timeout so long matches aren't cut off |

Images: Pulumi deploys the **newest build** of each one, i.e. whatever `api:latest` / `frontend:latest` points to in Artifact Registry (moved by every `integrate` build, see [Continuous deployment](#continuous-deployment)). It deploys the image by digest, so a new build always rolls out new pods, and puts the build's commit tag on the pods as `APP_VERSION` (and the label `app.kubernetes.io/version`).

Settings are in `deploy/Pulumi.dev.yaml`: `scaledownSeconds` (idle time before scaling to 0, default 300), `maxReplicas` (default 3), `firebaseApiKey` (the login page's Firebase web config, not secret), and optionally `apiTag` / `frontendTag` to pin a commit tag instead of the newest build (for a rollback) and `domain` (a real domain instead of sslip.io).

## One-time setup

```bash
brew install pulumi                                  # the Pulumi CLI
gcloud components install gke-gcloud-auth-plugin    # kubectl logs in to GKE through it (Pulumi uses an access token)
gcloud auth application-default login               # Pulumi's GCP provider uses these credentials

# Pulumi state goes in a GCS bucket (no Pulumi Cloud account needed)
gcloud storage buckets create gs://ac215-triage-pulumi --location=us-east1 --project=ac215-triage
cd deploy
pulumi login gs://ac215-triage-pulumi
export PULUMI_CONFIG_PASSPHRASE='<pick one, share it with the team>'   # encrypts secrets in the state
pulumi stack select dev --create
```

If a `triage-cluster` was already created by hand with `gcloud`, delete it first (`gcloud container clusters delete triage-cluster --region=us-east1`), or Pulumi fails with "already exists".

## Deploy

Cloud SQL must be on, or the API pod never becomes ready and `pulumi up` waits until it times out.

```bash
cd deploy
export PULUMI_CONFIG_PASSPHRASE='<the passphrase>'
pulumi preview          # what would change
pulumi up               # create / update (~10 min the first time: cluster + KEDA)
pulumi stack output url # https://triage-<ip>.sslip.io
```

After the first HTTPS deploy:
- The certificate takes ~15–60 min: `gcloud compute ssl-certificates describe triage-cert --global --format="value(managed.status)"` goes from `PROVISIONING` to `ACTIVE`. Until then `https://` fails.
- Add the domain (`pulumi stack output domain`) to Firebase → Authentication → Settings → **Authorized domains**, or login fails on the deployed site.

Normally you don't run this by hand: a merge into the `deploy` branch runs it in GitHub Actions (see [Continuous deployment](#continuous-deployment)). Running it locally deploys the same thing, the newest images.

```bash
pulumi stack output api_version        # the commit now deployed (also: kubectl get pods -L app.kubernetes.io/version, or curl <url>/api/health)

# roll back: pin the previous commit tag (from the Actions history or `gcloud artifacts docker images list`)
pulumi config set apiTag <sha>         # and/or frontendTag
pulumi up
# back to the newest build
pulumi config rm apiTag && pulumi up
```

A pin is saved in `Pulumi.dev.yaml`: commit it to the `deploy` branch, or the next CD run goes back to the newest build.

## Continuous deployment

Full reference (every job, credentials, procedures, troubleshooting): [docs/ci-cd.md](../docs/ci-cd.md).

Three branches, each merge done by hand; GitHub Actions does the rest:

```
feature branch ─PR─► main ─merge─► integrate ─────────────────────────► deploy
                     │             │                                    │
                     ci.yml:       ci.yml: the same tests, then         deploy.yml: pulumi up
                     lint, build,  build all images + push them to      with the newest images
                     unit, smoke,  Artifact Registry as <sha> + latest  (no tests, no builds)
                     integration,
                     e2e tests
```

| You do | GitHub Actions does |
|---|---|
| PR: feature branch → `main` | `ci.yml`: lint, build (+ unit tests), then the whole app in Docker: smoke, integration and browser e2e tests. Nothing is pushed |
| Merge `main` → `integrate` | `ci.yml`: the same tests, then the `push` job builds every image and pushes it as `<commit sha>` and `latest`. Alongside, the non-blocking **acceptance** test (below) |
| **Wait for that run to be green** | |
| Merge `integrate` → `deploy` | `deploy.yml`: `pulumi up`, which looks up `api:latest` / `frontend:latest` and rolls them out on GKE. The run's summary shows the deployed versions and the URL |

```bash
# the two merges, from the command line (or open PRs on GitHub: base integrate <- main, then deploy <- integrate)
git checkout integrate && git pull && git merge origin/main && git push
#   ... wait until the Actions run on integrate passes ...
git checkout deploy && git pull && git merge origin/integrate && git push
```

- **Merge to `deploy` only after the `integrate` run passes.** Until then `latest` still points to the previous build, and that's what gets deployed.
- `ci.yml` doesn't run on the `deploy` branch: those images were already tested on `integrate`.
- **Redeploy without a new commit** (e.g. after the cluster was destroyed and recreated): Actions → Deploy → **Run workflow** on `deploy`.
- **Cloud SQL must be on during a deploy** if an API pod is running: Pulumi waits for the new pod to pass `/health`. If the API is scaled to 0, the deploy only updates the template.
- Only one deploy runs at a time (`concurrency` in `deploy.yml`); a second merge waits for the first.

**Acceptance test (non-blocking).** On `integrate` (and the Run workflow button), the `acceptance` job in `ci.yml` runs the full RAG pipeline for real on one validation patient (`V005`): the API built from this commit, the real Cloud SQL database and real Gemini (`docker-compose.acceptance.yml`), scored by `src/patients/eval_matching.py` the same way as the full eval. The result table (expected vs. confirmed trial, rank, metrics, each step folded) appears on the run's summary page. A wrong match or an error shows as a warning there and never blocks `push` or a deploy. It needs Cloud SQL running; if Cloud SQL is stopped, the job fails, and that doesn't block anything either. Change the patient with `PATIENT:` in the job. To run the same check locally against your running API: `python src/patients/eval_matching.py V005 --markdown report.md --fail-on-miss`.

GitHub secrets it uses (added by the repo owner under Settings → Secrets and variables → Actions):

| Secret | What |
|---|---|
| `GCP_DEPLOY_KEY` | JSON key of the `triage-deploy` service account, used only by `deploy.yml`. Roles: Kubernetes Engine Admin and Browser (project), Service Account User on the Compute Engine default service account, Service Account Admin on `triage-service-acc`, Artifact Registry Administrator on `triage-artifact-repo`, Secret Manager Secret Accessor + Viewer on `DB_PASSWORD`, Storage Object Admin on `gs://ac215-triage-pulumi` |
| `PULUMI_CONFIG_PASSPHRASE` | The `dev` stack's passphrase (decrypts the DB password in Pulumi's state) |
| `GCP_CI_KEY` | (existing) `ci.yml`'s key (`github-ci`): pushes images (Artifact Registry Writer), `/health` in the smoke test, and the acceptance test (Cloud SQL Client + Vertex AI User on the project, Secret Manager Secret Accessor on `DB_PASSWORD`). It can't deploy |

## Scale to zero in practice

Step-by-step scaling demo (manual replica changes, load up and down, evidence and a screen recording): [docs/scaling-demo.md](../docs/scaling-demo.md). Recording of the scaling: [video on Google Drive](https://drive.google.com/file/d/1mX7rmBoxp4mO3Gtsg5cRnMtTM0TZ3bSy/view?usp=sharing).

```bash
$(pulumi stack output kubectl_login)   # point kubectl at the cluster
kubectl get pods -w                    # watch pods come and go (one line per status change); Ctrl+C
kubectl get httpscaledobjects          # the scaling rules
```

- After `scaledownSeconds` with no requests, `triage-api` and `triage-frontend` go to **0 pods**. The edge, the interceptor and KEDA keep running.
- The next request is held while a pod starts: about 30 s, or up to ~3 min if Autopilot has to add a node first. The page just loads slowly; it doesn't error.
- The patient list calls the API too, so the first page load after idle wakes both apps.

## Kubernetes logs

Container output goes to **Cloud Logging** automatically, with nothing to set up. CPU and memory go to **Cloud Monitoring**.

```bash
kubectl logs -f deploy/triage-api -c api              # the API: one [1]..[5] line per matching step
kubectl logs -f deploy/triage-api -c cloud-sql-proxy  # database connection
kubectl logs -f deploy/triage-frontend
kubectl logs -n keda -l app.kubernetes.io/component=interceptor   # routing + cold starts
kubectl top pods                                      # CPU / memory per pod

# history, kept after pods scale to 0 (kubectl logs only shows running pods)
gcloud logging read 'resource.type="k8s_container" AND resource.labels.cluster_name="triage-cluster" AND resource.labels.container_name="api" AND textPayload:"V029"' \
  --freshness=1d --order=asc --format='value(timestamp,textPayload)'
```

In the console: **Kubernetes Engine → Workloads → triage-api** (Logs and Observability tabs), **Logging → Logs Explorer** with the filter above, and **Monitoring → Dashboards → GKE**.

## Troubleshooting

- **`ImagePullBackOff`:** the Artifact Registry Reader binding is missing or new (it can take a minute). `kubectl describe pod <pod>` shows the 403.
- **API pod `1/2`:** `/health` is failing. Cloud SQL is off, or the proxy can't log in: `kubectl logs deploy/triage-api -c cloud-sql-proxy` (a `403` means the Workload Identity link is wrong).
- **Page hangs, then 502/504:** the pod didn't become ready within the interceptor's 300 s `readinessTimeout`. Check `kubectl get pods` and the interceptor logs.

## Cost

- **Always on while the cluster exists:** the GKE cluster fee (the free tier covers one Autopilot cluster per billing account), the load balancer, and the small KEDA, interceptor and edge pods.
- **Only while in use:** the API and frontend pods.
- So scaling to zero saves the app pods, not the cluster. When you're done, remove everything with `pulumi destroy`, and stop Cloud SQL.
