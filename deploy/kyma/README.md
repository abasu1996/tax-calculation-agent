# SAP BTP Kyma deployment

The image is `docker.io/megamind0079/tax-calculation-agent:20261228-065525` (Linux amd64) in a public Docker Hub repository. The public URL is `https://tax-calculation-agent.c-2c589ef.kyma.ondemand.com/`. A Kyma APIRule sends traffic only to SAP Application Router; its XSUAA route requires the `brainbox-tax-calculation-agent.Admin` scope. The Python API is a ClusterIP service with an ingress NetworkPolicy allowing only the router Pod in the same namespace.

The APIRule uses `noAuth` because SAP Application Router performs the browser login and scope check. Keep the router and backend in the same namespace. The backend is deliberately limited to one replica because it uses SQLite on a single persistent volume. The volume holds both the library database and its encryption key.

Workflow requests can take longer than the Application Router destination's default timeout. The backend allows 180 seconds, the router destination in `router.yaml` allows 200,000 milliseconds, and the APIRule allows 210 seconds. Keep these limits in ascending order when changing them.

## Prerequisites

- The `bbxkyma` namespace and `access-admin.yaml` RoleBinding are already applied in this cluster. The binding grants `anim@brainbox.consulting` the Kubernetes `edit` ClusterRole in that namespace.
- A kubeconfig for this cluster and the `kubectl-oidc_login` helper (`brew install int128/kubelogin/kubelogin` on macOS).
- The BTP Service Operator and the `xsuaa` service offering with the `application` plan available in the subaccount.
- A default StorageClass that can provision a 1 GiB ReadWriteOnce volume.
- The root `.env` file with the six `AICORE_*` variables used by the app. Do not put it in the image or in source control.

## Apply

Set `KUBECONFIG` to your downloaded kubeconfig and `NAMESPACE` to `bbxkyma`. A missing kubeconfig makes `kubectl` fall back to `localhost:8080`. The script reads the quoted values in `.env` and sends them directly to Kubernetes as a Secret without printing them.

```sh
export KUBECONFIG=/path/to/kyma-kubeconfig
export NAMESPACE=bbxkyma
my_tax_agent/bin/python deploy/kyma/create_aicore_secret.py "$NAMESPACE"
kubectl -n "$NAMESPACE" apply -f deploy/kyma/backend.yaml
kubectl -n "$NAMESPACE" rollout status deployment/tax-calculation-agent --timeout=5m
kubectl -n "$NAMESPACE" apply -f deploy/kyma/xsuaa.yaml
kubectl -n "$NAMESPACE" get serviceinstance tax-agent-xsuaa
kubectl -n "$NAMESPACE" get servicebinding tax-agent-xsuaa-binding
kubectl -n "$NAMESPACE" get secret tax-agent-xsuaa-binding
kubectl -n "$NAMESPACE" apply -f deploy/kyma/router.yaml
kubectl -n "$NAMESPACE" rollout status deployment/tax-calculation-agent-router --timeout=5m
kubectl -n "$NAMESPACE" get apirule tax-calculation-agent
```

Wait until the XSUAA ServiceInstance and ServiceBinding are ready and the binding Secret exists before applying `router.yaml`. If the service operator cannot create them, inspect `kubectl -n "$NAMESPACE" describe serviceinstance tax-agent-xsuaa` and the binding status.

After XSUAA provisions the role collection, assign **Brainbox Tax Agent Admin** to your user in the BTP subaccount under **Security → Role Collections**. The application route is intended to reject users without that role. An unauthenticated browser should be redirected to XSUAA; it should not receive the app or API data. Check the APIRule status and its description if the public URL does not work.

If sign-in ends in **Forbidden**, inspect the Application Router log. A message with `required scopes: brainbox-tax-calculation-agent!t229670.Admin` and `user scopes: openid` means the signed-in user has no application role in that token. In the Kyma runtime's BTP subaccount, check that **Brainbox Tax Agent Admin** contains the **Admin** role for application identifier `brainbox-tax-calculation-agent!t229670`. In its **Users** section, check the exact signed-in user ID and its identity provider; an assignment to the same email under a different identity provider does not grant the scope. Open the app in a new private browser session after correcting the assignment so XSUAA issues a fresh token. The Kubernetes `edit` RoleBinding controls cluster access and does not grant this application scope.

The backend sets `APP_PUBLIC_ORIGIN` to the public HTTPS URL. Mutation requests must carry that exact `Origin` header. Its host allowlist includes the Kyma route and the internal service. If the host name changes, update `backend.yaml`, `xsuaa.yaml`, and `router.yaml` together, then redeploy.

The initial Kyma database starts with the app's two default specialists. To update the image later, build for `linux/amd64`, push a new tag, update the image in `backend.yaml`, and apply it. Keep a backup of the PVC data before replacing or deleting the volume.

Sources: [Kyma APIRule v2](https://kyma-project.io/external-content/api-gateway/docs/user/custom-resources/apirule/04-10-apirule-custom-resource.html), [SAP's standalone Application Router sample](https://github.com/SAP-samples/kyma-runtime-samples/tree/main/standalone-approuter), [SAP BTP role collection assignment](https://help.sap.com/docs/btp/sap-business-technology-platform/assigning-role-collections-to-users-or-user-groups).
