# Kubernetes scaling demo

How to show the GKE deployment scaling up and down, both by setting the replica count by hand and by increasing and decreasing the load, and how to capture commands, logs, screenshots and a screen recording as evidence.

**Background:** **KEDA** controls how many pods the API and frontend run, not the load balancer. It counts requests in flight through its interceptor and aims for:

| App | Target per pod | Min | Max | Scale to 0 after |
|---|---|---|---|---|
| `triage-api` | 2 requests in flight | 0 | 3 | 300 s with no requests |
| `triage-frontend` | 20 requests in flight | 0 | 3 | 300 s with no requests |

These settings are in `deploy/__main__.py` (`scaled_object(...)`) and `deploy/Pulumi.dev.yaml` (`scaledownSeconds`, `maxReplicas`). The edge nginx, the KEDA pods and the load balancer stay the same throughout. Only the app pods (and, if needed, Autopilot's nodes) change.

---

## 1. Setup

### Option A: your Mac

```bash
brew install hey                                                 # load-testing tool (once)
export PATH="/opt/homebrew/share/google-cloud-sdk/bin:$PATH"     # so kubectl can log in to GKE

# connect kubectl to the cluster
gcloud container clusters get-credentials triage-cluster --region=us-east1 --project=ac215-triage

# the site's address
URL=https://triage-8-233-100-184.sslip.io
```

The address changes if the stack is destroyed and recreated. To get the current one, run this from `deploy/`:

```bash
cd ~/Downloads/ac215_triage/ac215_Triage/deploy
$(pulumi stack output kubectl_login)    # same as the gcloud get-credentials line above
URL=$(pulumi stack output url)
echo $URL
```

### Option B: Cloud Shell, inside the GCP console (best for a video)

Open [console.cloud.google.com](https://console.cloud.google.com), project `ac215-triage`, and click **Activate Cloud Shell** (`>_`, top right). `kubectl` and `gcloud` are already installed there.

```bash
gcloud container clusters get-credentials triage-cluster --region=us-east1 --project=ac215-triage
URL=https://triage-8-233-100-184.sslip.io
```

Cloud Shell doesn't have `hey`. Use the `curl` loop in [§3](#3-load-based-scaling-increase-and-decrease-the-load) instead.

### Before you start

- **Cloud SQL must be running.** API pods only become `Ready` when `/health` reaches the database.
  ```bash
  gcloud sql instances describe trial-matcher-postgres --project=ac215-triage --format="value(state)"   # RUNNABLE
  ```
- **Start from 0 pods:** no traffic to the site for about 5 minutes.
  ```bash
  kubectl get deploy triage-api triage-frontend     # READY 0/0
  ```
- **Do a dry run first.** The first scale-up may have to wait for Autopilot to add a node (2–3 min). Later runs are faster.

---

## 2. Manual scaling (set the replica count up and down)

`kubectl scale deploy triage-api --replicas=3` **doesn't stick**: KEDA owns the replica count and resets it within seconds. Change KEDA's **minimum** instead:

```bash
# terminal 1: watch the API pods (one new line per status change)
kubectl get pods -l app=triage-api -w

# terminal 2: scale UP to at least 3 API pods
kubectl patch httpscaledobject triage-api --type=merge -p '{"spec":{"replicas":{"min":3}}}'
kubectl get deploy triage-api            # READY 0/3 → 3/3 (about 1–3 min)
kubectl get hpa keda-hpa-triage-api      # REPLICAS 3

# scale DOWN: minimum back to 0
kubectl patch httpscaledobject triage-api --type=merge -p '{"spec":{"replicas":{"min":0}}}'
#   the pods go away after the 300 s idle window → READY 0/0
```

**Always run the second patch** to put the minimum back to 0. Otherwise 3 API pods keep running and cost money. The next `pulumi up` or CD deploy also resets it to 0, since Pulumi is the source of truth.

In terminal 1, you'll see each pod go `Pending` → `Init:0/1` (the Cloud SQL proxy sidecar starting) → `PodInitializing` → `Running`, and later `Terminating` when scaling down.

---

## 3. Load-based scaling (increase and decrease the load)

Send many **simultaneous** requests to `/api/health`. It needs no login, makes no Gemini calls (free), and goes through the full path: load balancer → nginx → KEDA interceptor → API pod.

```bash
# terminal 1: watch
kubectl get pods -l app=triage-api -w

# terminal 2: INCREASE the load: 50 requests at a time for 2 minutes
hey -z 2m -c 50 $URL/api/health
#   Cloud Shell (no hey): 2000 requests, 50 at a time
#   seq 2000 | xargs -P 50 -I{} curl -s -o /dev/null $URL/api/health
```

- 50 in flight ÷ 2 per pod means KEDA wants 25 pods, so it scales to the **maximum of 3**.
- The first pod from 0 takes about 30 s. The interceptor holds those first requests until it's ready.

**Decrease the load:** stop `hey` (Ctrl+C) or let it finish. Extra pods are removed as load falls, and the last pod goes after **300 s with no requests**. Keep watching for about 5–6 minutes.

**Scale the frontend instead:** hit the site's root page. It adds pods when more than 20 requests are in flight:

```bash
kubectl get pods -l app=triage-frontend -w
hey -z 2m -c 50 $URL/
```

**Don't load-test with real matches** (`/api/patients/{id}/match`). Each match makes about 15 Gemini calls, so 50 at once costs money, hits Vertex AI rate limits, and needs a login.

---

## 4. Evidence: commands, logs, screenshots

Take these **after each scale-up and after each scale-down**:

```bash
kubectl get deploy triage-api                     # READY 3/3, then 0/0
kubectl get pods -l app=triage-api -o wide        # the pods and the nodes they run on
kubectl get hpa keda-hpa-triage-api               # REPLICAS column (KEDA's autoscaler)
kubectl get httpscaledobject triage-api           # the scaling rule: min / max
kubectl describe hpa keda-hpa-triage-api | tail -15
#   Events, e.g.  "New size: 3; reason: external metric … above target"
kubectl get events --field-selector involvedObject.name=triage-api --sort-by=.lastTimestamp
#   "Scaled up replica set triage-api-… from 0 to 3", "Scaled down … from 3 to 0"
kubectl top pods                                  # CPU / memory while under load
```

`hey`'s summary at the end is a good log too: total requests, requests per second, latency spread and status codes (all should be `200`). The slowest few are the requests held during the cold start.

### Cloud Logging (kept after the pods are gone)

GCP console → **Logging → Logs Explorer**, then paste:

```
logName="projects/ac215-triage/logs/events"
jsonPayload.involvedObject.name=~"triage-api"
jsonPayload.reason=("ScalingReplicaSet" OR "SuccessfulRescale" OR "Scheduled" OR "Killing")
```

This shows each scaling step with a timestamp: the replica set scaling up or down, the HPA rescaling, pods scheduled, pods stopped. From the terminal:

```bash
gcloud logging read 'logName="projects/ac215-triage/logs/events" AND jsonPayload.involvedObject.name:"triage-api" AND jsonPayload.reason=("ScalingReplicaSet" OR "SuccessfulRescale")' \
  --project=ac215-triage --freshness=1h --order=asc \
  --format='table(timestamp, jsonPayload.reason, jsonPayload.message)'
```

### Screenshots worth taking

1. `kubectl get deploy triage-api` at **0/0**, then **3/3**, then **0/0** again.
2. The `kubectl get pods -w` output showing pods being created and terminated.
3. `kubectl describe hpa keda-hpa-triage-api` events.
4. The Logs Explorer query above, with the scale-up and scale-down events.
5. GCP console → **Kubernetes Engine → Workloads → `triage-api`**: the pod list at 3 pods, and the **Observability** tab's replica / CPU graph rising and falling. These graphs lag 1–2 minutes behind.
6. `hey`'s summary.

---

## 5. Recording a video on GCP

Do the demo inside the GCP console, so everything on screen is GCP:

1. Open **Kubernetes Engine → Workloads → `triage-api`** in the browser. It shows the pods and replica count and refreshes by itself.
2. Open **Cloud Shell** at the bottom of the same window and run the setup from [§1 Option B](#option-b-cloud-shell-inside-the-gcp-console-best-for-a-video). Open a second Cloud Shell tab with the **+** button.
3. Start recording on the Mac: **Cmd + Shift + 5** → *Record Selected Portion* → select the browser window → *Record*. Stop with the ⏹ icon in the menu bar. The video is saved to the Desktop.

**Shot list** (about 8–10 min of footage, so speed up the waiting parts when editing):

| # | On screen | Command (Cloud Shell) |
|---|---|---|
| 1 | Workloads page: `triage-api` at 0/0 | `kubectl get deploy triage-api` |
| 2 | Start watching pods | tab 1: `kubectl get pods -l app=triage-api -w` |
| 3 | **Increase the load** | tab 2: `seq 2000 \| xargs -P 50 -I{} curl -s -o /dev/null $URL/api/health` |
| 4 | Pods appear → Running, Workloads page shows 3/3 | `kubectl get hpa keda-hpa-triage-api` |
| 5 | **Decrease the load**: the loop finishes or Ctrl+C. Say that KEDA waits 300 s with no traffic | (wait ~5 min, pause or cut) |
| 6 | Pods Terminating → 0/0 | `kubectl get deploy triage-api` |
| 7 | **Manual scaling**: min 3 → pods come up → min 0 → pods go away | the two `kubectl patch` commands from [§2](#2-manual-scaling-set-the-replica-count-up-and-down) |
| 8 | (optional) Logs Explorer events, Observability tab graph | the query from [§4](#cloud-logging-kept-after-the-pods-are-gone) |

**Tips:**
- Bump the Cloud Shell font (⚙ → Text size) so commands are readable in the video.
- Do one dry run before recording, so the first-node delay doesn't happen on camera.
- You can run `hey` from the Mac in a window next to the browser instead of the `curl` loop, if you prefer its summary.

---

## 6. Troubleshooting

| What you see | Why | Fix |
|---|---|---|
| Pods stay at `Init:0/1` or `Running` but not `Ready` (`0/2`) | Cloud SQL is stopped, so `/health` fails | `gcloud sql instances patch trial-matcher-postgres --activation-policy=ALWAYS --project=ac215-triage` |
| Pods `Pending` for a few minutes | Autopilot is adding a node | Wait. `kubectl describe pod <name>` shows "TriggeredScaleUp" |
| `kubectl scale … --replicas=3` goes back to 0 | KEDA owns the replica count | Use the `kubectl patch httpscaledobject` commands in §2 |
| Only 1 pod under load | Not enough requests **at the same time** | Raise `-c` (or `-P`). Fast requests finish quickly, so keep concurrency at 50 |
| Pods don't go back to 0 | Something is still sending requests, or the minimum is still 3 | Stop all load, check `kubectl get httpscaledobject triage-api` shows MIN 0, wait 5+ min |
| `hey` errors / TLS errors | Wrong or old URL | `pulumi stack output url` from `deploy/` |
| `kubectl`: "gke-gcloud-auth-plugin not found" | The plugin isn't on your PATH (Mac) | `export PATH="/opt/homebrew/share/google-cloud-sdk/bin:$PATH"` |
| `HPA TARGETS` shows a huge negative number | KEDA reports "no metric" while the app is at 0 | Normal, ignore it |

---

## 7. Clean up

```bash
kubectl patch httpscaledobject triage-api --type=merge -p '{"spec":{"replicas":{"min":0}}}'   # if you changed it
kubectl get httpscaledobject                     # MIN 0 for both
kubectl get deploy triage-api triage-frontend    # 0/0 after ~5 min with no traffic
```

To stop paying for the cluster and database altogether: `pulumi destroy` from `deploy/`, and `gcloud sql instances patch trial-matcher-postgres --activation-policy=NEVER --project=ac215-triage` (see [ci-cd.md → Take everything down](ci-cd.md#take-everything-down-stop-paying)).
