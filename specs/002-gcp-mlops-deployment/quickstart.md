# Quickstart Reproducible: Etapa Local y Despliegue GCP (`002`)

**Feature**: `002-gcp-mlops-deployment`

---

## 1. Ejecución Local Reproducible con Contenedor (Evidencia Semana 2)

Cualquier persona con Docker puede levantar los almacenes y probar la imagen productiva sin instalar Python local:

```powershell
# 1. Levantar Qdrant y Neo4j 2026.05 + GDS
docker compose up -d

# 2. Construir la imagen multi-stage CPU-only identificable por versión
docker build --build-arg APP_VERSION=local-dev -t riskrag-webapp:local-dev .

# 3. Ejecutar el contenedor inyectando configuración y secreto al arrancar (sin .env dentro de la imagen)
docker run --rm -p 8000:8000 `
  --network host `
  -e NEO4J_URI=bolt://127.0.0.1:7687 `
  -e NEO4J_PASSWORD=riskrag-local `
  -e QDRANT_URL=http://127.0.0.1:6333 `
  -e LLM_PROVIDER=gemini `
  -e LLM_SYNTH_PROVIDER=gemini `
  -e LLM_SYNTH_MODEL=gemini-2.5-flash `
  -e GEMINI_API_KEY="$env:GEMINI_API_KEY" `
  riskrag-webapp:local-dev
```

*(Nota en Windows Docker Desktop sin `--network host`: usar `host.docker.internal` en `NEO4J_URI` y `QDRANT_URL`).*

### Comprobación de endpoints operativos
```powershell
curl http://localhost:8000/healthz
curl http://localhost:8000/readyz
curl http://localhost:8000/metrics
```

---

## 2. Empaquetado y Subida de Datos Pre-Ingeridos a GCS

Una vez creada la cuenta GCP, el proyecto `<PROJECT_ID>` y aplicado Terraform:

```powershell
# Detener contenedores locales 10 segundos para snapshot consistente en disco
docker compose stop
./scripts/package_and_upload_seeds.ps1 -ProjectId "<PROJECT_ID>" -BucketName "<PROJECT_ID>-riskrag-seed"
docker compose start
```

---

## 3. Aprovisionamiento IaC con Terraform (Evidencia Semana 5)

```powershell
cd infra/terraform/envs/prod
terraform init -backend-config="bucket=<PROJECT_ID>-tfstate"
terraform plan -var="project_id=<PROJECT_ID>"
terraform apply -var="project_id=<PROJECT_ID>"
```

Conectar `kubectl` al clúster GKE Zonal recién creado:
```powershell
gcloud container clusters get-credentials riskrag-prod-gke --zone us-central1-a --project <PROJECT_ID>
kubectl get nodes
```

---

## 4. Despliegue en Kubernetes + Observabilidad Helm (Evidencia Semana 4)

```powershell
# 1. Namespaces y Secretos (fuera de Git)
kubectl apply -f infra/k8s/00-namespaces.yaml
kubectl -n riskrag create secret generic riskrag-secrets `
  --from-literal=GEMINI_API_KEY="<TU_GEMINI_API_KEY>" `
  --from-literal=NEO4J_PASSWORD="<TU_PASSWORD_FUERTE>"

# 2. ConfigMap, StatefulSets (hidratados desde GCS) y WebApp
kubectl apply -f infra/k8s/01-configmap.yaml
kubectl apply -f infra/k8s/03-qdrant-statefulset.yaml
kubectl apply -f infra/k8s/04-neo4j-statefulset.yaml
kubectl apply -f infra/k8s/05-webapp-deployment.yaml

# 3. Prometheus, Grafana y Fluent Bit con Helm
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo add grafana https://grafana.github.io/helm-charts
helm repo add fluent https://fluent.github.io/helm-charts
helm repo update

helm upgrade --install prometheus prometheus-community/prometheus -n monitoring -f infra/helm/prometheus-values.yaml
helm upgrade --install grafana grafana/grafana -n monitoring -f infra/helm/grafana-values.yaml
helm upgrade --install fluent-bit fluent/fluent-bit -n monitoring -f infra/helm/fluent-bit-values.yaml
```

---

## 5. Apagado FinOps (`$0/hora` al terminar de trabajar)

```powershell
cd infra/terraform/envs/prod
terraform destroy -var="project_id=<PROJECT_ID>"
```
*(O ejecutar desde GitHub Actions → `Terraform Lifecycle` → `action: destroy`).*
