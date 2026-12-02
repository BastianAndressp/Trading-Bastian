# Azure Container Apps

El backend se despliega desde `../backend` como una aplicación de servicio persistente. Sigue los comandos de despliegue del README raíz. Mantén una única réplica (`minReplicas=1`, `maxReplicas=1`) porque el motor y su control viven en memoria.
