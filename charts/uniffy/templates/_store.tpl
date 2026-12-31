{{/*
A data store in one pod with one volume.
  root, workload  the chart and the values block of the store
  component       name suffix and label
  port            number, also the name of the port is the component
  uid, gid        user of the image
  grace           seconds to stop
  files           content of a ConfigMap, empty for none
  secrets         generated Secrets whose change restarts the pod
  pod             containers and volumes. The volume of the store is named data
*/}}
{{- define "uniffy.store" -}}
{{- $name := printf "%s-%s" (include "uniffy.fullname" .root) .component -}}
{{- $scope := dict "root" .root "component" .component "workload" .workload -}}
{{- $own := include "uniffy.secretChecksums" (dict "root" .root "secrets" .secrets) | fromYaml -}}
{{- with .files -}}
{{- $_ := set $own "checksum/config" (toYaml . | sha256sum) -}}
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ $name }}
  labels: {{- include "uniffy.labels" $scope | nindent 4 }}
data: {{- toYaml . | nindent 2 }}
---
{{ end -}}
apiVersion: v1
kind: Service
metadata:
  name: {{ $name }}
  labels: {{- include "uniffy.labels" $scope | nindent 4 }}
spec:
  selector: {{- include "uniffy.selectorLabels" $scope | nindent 4 }}
  ports:
    - name: {{ .component }}
      port: {{ .port }}
      targetPort: {{ .component }}
---
apiVersion: v1
kind: ServiceAccount
metadata:
  name: {{ $name }}
  labels: {{- include "uniffy.labels" $scope | nindent 4 }}
automountServiceAccountToken: false
---
apiVersion: apps/v1
kind: StatefulSet
metadata:
  name: {{ $name }}
  labels: {{- include "uniffy.labels" $scope | nindent 4 }}
spec:
  replicas: 1
  serviceName: {{ $name }}
  selector:
    matchLabels: {{- include "uniffy.selectorLabels" $scope | nindent 6 }}
  template:
    metadata:
      labels: {{- include "uniffy.podLabels" $scope | nindent 8 }}
      {{- with include "uniffy.podAnnotations" (merge (dict "own" $own) $scope) | fromYaml }}
      annotations: {{- toYaml . | nindent 8 }}
      {{- end }}
    spec:
      serviceAccountName: {{ $name }}
      automountServiceAccountToken: false
      enableServiceLinks: false
      terminationGracePeriodSeconds: {{ .grace }}
      securityContext:
        {{- include "uniffy.podSecurity" (dict "uid" .uid "gid" .gid) | nindent 8 }}
        # Without it, every start walks through all files of the volume.
        fsGroupChangePolicy: OnRootMismatch
      {{- with include "uniffy.scheduling" $scope | trim }}
      {{- . | nindent 6 }}
      {{- end }}
      {{- .pod | nindent 6 }}
  volumeClaimTemplates:
    - apiVersion: v1
      kind: PersistentVolumeClaim
      metadata:
        name: data
        labels: {{- include "uniffy.selectorLabels" $scope | nindent 10 }}
      spec:
        accessModes: [ReadWriteOnce]
        {{- with .workload.persistence.storageClass }}
        storageClassName: {{ . }}
        {{- end }}
        resources:
          requests:
            storage: {{ .workload.persistence.size }}
{{- end }}

{{/* Image of a component with an image block of its own. */}}
{{- define "uniffy.storeImage" -}}
{{- $image := .workload.image -}}
{{- include "uniffy.image" (dict "root" .root "registry" $image.registry "name" $image.name "tag" $image.tag "digest" $image.digest) -}}
{{- end }}
