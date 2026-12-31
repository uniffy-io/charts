{{- define "uniffy.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 36 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 36 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 36 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end }}

{{- define "uniffy.selectorLabels" -}}
app.kubernetes.io/name: {{ default .root.Chart.Name .root.Values.nameOverride | trunc 63 | trimSuffix "-" }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{/* The chart's own labels win, so that a custom label can never break a selector. */}}
{{- define "uniffy.labels" -}}
{{- $own := include "uniffy.selectorLabels" . | fromYaml -}}
{{- $_ := set $own "app.kubernetes.io/part-of" "uniffy" -}}
{{- $_ := set $own "app.kubernetes.io/version" .root.Chart.AppVersion -}}
{{- $_ := set $own "app.kubernetes.io/managed-by" .root.Release.Service -}}
{{- $_ := set $own "helm.sh/chart" (printf "%s-%s" .root.Chart.Name .root.Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-") -}}
{{- toYaml (merge $own .root.Values.global.labels) -}}
{{- end }}

{{- define "uniffy.podLabels" -}}
{{- $own := include "uniffy.selectorLabels" . | fromYaml -}}
{{- $_ := set $own "app.kubernetes.io/part-of" "uniffy" -}}
{{- toYaml (merge $own .workload.podLabels .root.Values.global.labels) -}}
{{- end }}

{{- define "uniffy.podAnnotations" -}}
{{- $own := default dict .own -}}
{{- toYaml (merge (deepCopy $own) .workload.podAnnotations .root.Values.global.podAnnotations) -}}
{{- end }}

{{/* registry, name, tag, digest */}}
{{- define "uniffy.image" -}}
{{- $repository := printf "%s/%s" (default .registry .root.Values.global.imageRegistry | trimSuffix "/") .name -}}
{{- if .digest -}}
{{- if .tag }}{{ printf "%s:%s@%s" $repository .tag .digest }}{{ else }}{{ printf "%s@%s" $repository .digest }}{{ end -}}
{{- else -}}
{{- printf "%s:%s" $repository .tag -}}
{{- end -}}
{{- end }}

{{- define "uniffy.appImage" -}}
{{- $names := dict "backend" "uniffy" "media" "uniffy-media-worker" "frontend" "uniffy-frontend" -}}
{{- $image := .root.Values.image -}}
{{- include "uniffy.image" (dict "root" .root "registry" $image.registry "name" (index $names .image) "tag" (default .root.Chart.AppVersion $image.tag) "digest" (index $image.digests .image)) -}}
{{- end }}

{{/* A value for a settings file. Printed directly, a large number would become 1e+09. */}}
{{- define "uniffy.settingValue" -}}
{{- if kindIs "string" . }}{{ . }}{{ else }}{{ toJson . }}{{ end -}}
{{- end }}

{{- define "uniffy.publicUrl" -}}
{{- default (printf "https://%s" .Values.hostname) .Values.publicUrl | trimSuffix "/" -}}
{{- end }}

{{- define "uniffy.containerSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
{{- end }}

{{- define "uniffy.podSecurity" -}}
runAsNonRoot: true
runAsUser: {{ .uid }}
runAsGroup: {{ .gid }}
fsGroup: {{ .gid }}
seccompProfile:
  type: RuntimeDefault
{{- end }}

{{/* Placement of a pod. The workload wins over the global setting. */}}
{{- define "uniffy.scheduling" -}}
{{- with default .root.Values.global.nodeSelector .workload.nodeSelector }}
nodeSelector: {{- toYaml . | nindent 2 }}
{{- end }}
{{- with default .root.Values.global.tolerations .workload.tolerations }}
tolerations: {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .workload.affinity }}
affinity: {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .workload.priorityClassName }}
priorityClassName: {{ . }}
{{- end }}
{{- with .root.Values.global.imagePullSecrets }}
imagePullSecrets: {{- toYaml . | nindent 2 }}
{{- end }}
{{- end }}

{{/* Spreads the pods of a Deployment over the nodes, unless the workload has its own rules. */}}
{{- define "uniffy.topologySpread" -}}
{{- if .workload.topologySpreadConstraints -}}
{{- toYaml .workload.topologySpreadConstraints -}}
{{- else -}}
- maxSkew: 1
  topologyKey: kubernetes.io/hostname
  whenUnsatisfiable: ScheduleAnyway
  nodeTaintsPolicy: Honor
  labelSelector:
    matchLabels: {{- include "uniffy.selectorLabels" . | nindent 6 }}
  matchLabelKeys: [pod-template-hash]
{{- end -}}
{{- end }}

{{- define "uniffy.configChecksum" -}}
{{- toYaml .Values.config | sha256sum -}}
{{- end }}

{{/* Port of an address with scheme. */}}
{{- define "uniffy.urlPort" -}}
{{- $url := urlParse . -}}
{{- $port := regexFind ":[0-9]+$" $url.host | trimPrefix ":" -}}
{{- if $port }}{{ $port }}{{ else if eq $url.scheme "https" }}443{{ else }}80{{ end -}}
{{- end }}
