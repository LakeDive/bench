#!/usr/bin/env bash
# Run once by a cluster admin (with the admin's own kubeconfig): creates the ldbench namespace, a service
# account that can only deploy into it (rbac.yaml), an optional resource quota, and writes a kubeconfig that
# holds nothing but a time-limited token of that service account. It also locks the namespace down: Pod Security
# `baseline` (no way from its pods to the nodes), no API token in pods that do not ask for one, the admission
# policy of policy.yaml (nothing that outlives the token, no Services open to the outside) and the NetworkPolicy of
# network.yaml (the services accept only the namespace's own pods). Hand the kubeconfig to ldbench, e.g. as the
# repository secret LDBENCH_KUBECONFIG (gh secret set LDBENCH_KUBECONFIG < ldbench.kubeconfig).
#
#   deploy/kubernetes/access/grant.sh [-n namespace] [-d duration] [-o file] [--cpu N --memory SIZE]
#
#   -n         namespace (default ldbench)
#   -d         token lifetime (default 720h; the API server may cap it). Re-run for a new one.
#   -o         output kubeconfig (default ./ldbench.kubeconfig, mode 600)
#   --cpu      quota: total CPU limits of all pods in the namespace (default: no quota)
#   --memory   quota: total memory limits (e.g. 24Gi)
#   --default-cpu / --default-memory   limits of containers that set none (with a quota; default 4 / 4Gi)
#   --server   API server URL written into the kubeconfig (default: the one of the current context)
#   --allow-from-namespace NS   pods of namespace NS may reach the services too (a CI runner inside the cluster)
#   --restrict-egress      pods of the namespace reach only each other and the cluster's DNS (network-egress.yaml), not
#              the internal network or a cloud's metadata address. For runs of code you do not trust, such as pull
#              requests. Not with your own S3 storage (stack mode external) or a node-local DNS cache.
#   --registry-auth FILE   a docker config.json with the login of one private registry: stored as the pull secret
#              `regcred` of the namespace (cluster profiles name it in image_pull_secrets). The service account can
#              read it, so give a file with one read-only login, not your own ~/.docker/config.json
#   --without-admission-policy   go on when the cluster has no ValidatingAdmissionPolicy (Kubernetes before 1.30).
#              Only after adding the rules of policy.yaml with Kyverno or Gatekeeper
#
# Revoke: kubectl delete rolebinding ldbench-deployer -n <namespace>, which takes effect at once for every token.
# Running this script again issues a new token but the old one stays valid until it expires; to invalidate it
# early, delete the service account and run the script again.
set -euo pipefail

NAMESPACE=ldbench DURATION=720h OUT=ldbench.kubeconfig CPU="" MEMORY="" SERVER="" DEFAULT_CPU=4 DEFAULT_MEMORY=4Gi REGISTRY_AUTH="" ALLOW_FROM=""
EGRESS="" NO_POLICY=""
while [ $# -gt 0 ]; do
  case "$1" in
    -n) NAMESPACE=$2; shift 2 ;;
    -d) DURATION=$2; shift 2 ;;
    -o) OUT=$2; shift 2 ;;
    --cpu) CPU=$2; shift 2 ;;
    --memory) MEMORY=$2; shift 2 ;;
    --server) SERVER=$2; shift 2 ;;
    --default-cpu) DEFAULT_CPU=$2; shift 2 ;;
    --default-memory) DEFAULT_MEMORY=$2; shift 2 ;;
    --registry-auth) REGISTRY_AUTH=$2; shift 2 ;;
    --allow-from-namespace) ALLOW_FROM=$2; shift 2 ;;
    --restrict-egress) EGRESS=1; shift ;;
    --without-admission-policy) NO_POLICY=1; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done
here=$(cd "$(dirname "$0")" && pwd)

# before anything is created. The output is read whole: `kubectl | grep -q` fails now and then with pipefail, when grep
# stops reading at the first match
resources=$(kubectl api-resources --api-group=admissionregistration.k8s.io -o name)
if grep -q '^validatingadmissionpolicies' <<<"$resources"; then
  NO_POLICY=""
elif [ -z "$NO_POLICY" ]; then
  echo "this cluster has no ValidatingAdmissionPolicy (Kubernetes before 1.30). Without the rules of policy.yaml the" \
       "service account can create tokens that do not expire and Services that take over other addresses. Add them" \
       "with Kyverno or Gatekeeper, then run this again with --without-admission-policy" >&2
  exit 1
fi

kubectl get namespace "$NAMESPACE" >/dev/null 2>&1 || kubectl create namespace "$NAMESPACE"
kubectl label namespace "$NAMESPACE" app.kubernetes.io/part-of=ldbench pod-security.kubernetes.io/enforce=baseline \
  pod-security.kubernetes.io/warn=baseline --overwrite >/dev/null
kubectl apply -n "$NAMESPACE" -f "$here/rbac.yaml"
kubectl patch serviceaccount default -n "$NAMESPACE" -p '{"automountServiceAccountToken": false}' >/dev/null
if [ -z "$NO_POLICY" ]; then
  sed "s/NAMESPACE/$NAMESPACE/g" "$here/policy.yaml" | kubectl apply -f -
fi
{
  cat "$here/network.yaml"
  if [ -n "$ALLOW_FROM" ]; then
    echo "        - namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: \"$ALLOW_FROM\"}}"
  fi
} | kubectl apply -n "$NAMESPACE" -f -
if [ -n "$EGRESS" ]; then
  kubectl apply -n "$NAMESPACE" -f "$here/network-egress.yaml"
fi
if [ -n "$CPU" ] || [ -n "$MEMORY" ]; then
  kubectl apply -n "$NAMESPACE" -f - <<EOF
apiVersion: v1
kind: ResourceQuota
metadata: {name: ldbench, labels: {app.kubernetes.io/part-of: ldbench}}
spec:
  hard:
    ${CPU:+limits.cpu: "$CPU"}
    ${MEMORY:+limits.memory: "$MEMORY"}
    pods: "20"
---
# pods that set no limits (e.g. a run without resources.cpus) get these, so the quota can admit them
apiVersion: v1
kind: LimitRange
metadata: {name: ldbench, labels: {app.kubernetes.io/part-of: ldbench}}
spec:
  limits:
    - type: Container
      default: {cpu: "${DEFAULT_CPU}", memory: "${DEFAULT_MEMORY}"}
      defaultRequest: {cpu: "500m", memory: "1Gi"}
EOF
fi

if [ -n "$REGISTRY_AUTH" ]; then
  kubectl create secret generic regcred -n "$NAMESPACE" --type=kubernetes.io/dockerconfigjson \
    --from-file=.dockerconfigjson="$REGISTRY_AUTH" --dry-run=client -o yaml | kubectl apply -f -
fi

token=$(kubectl create token ldbench-deployer -n "$NAMESPACE" --duration "$DURATION")
cluster=$(kubectl config view --minify -o jsonpath='{.contexts[0].context.cluster}')
SERVER=${SERVER:-$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')}
ca=$(kubectl config view --minify --raw -o jsonpath='{.clusters[0].cluster.certificate-authority-data}')
if [ -z "$ca" ]; then
  ca_file=$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.certificate-authority}')
  ca=$(base64 -w0 < "$ca_file")
fi

umask 077
cat > "$OUT" <<EOF
apiVersion: v1
kind: Config
clusters:
  - name: $cluster
    cluster: {server: "$SERVER", certificate-authority-data: "$ca"}
users:
  - name: ldbench-deployer
    user: {token: "$token"}
contexts:
  - name: ldbench
    context: {cluster: $cluster, user: ldbench-deployer, namespace: $NAMESPACE}
current-context: ldbench
EOF
echo "wrote $OUT: service account $NAMESPACE/ldbench-deployer, token valid for $DURATION" >&2
