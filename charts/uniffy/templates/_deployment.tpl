{{/*
A Deployment of one process.
  component  name suffix and label
  workload   its values block
  process    row in process-access.yaml, empty for a pod without any access
  image      backend, media or frontend
  uid        user and group of the image
  command, port, portName, probe, grace, waitForSchema, scratch, tmpSize
*/}}
{{- define "uniffy.deployment" -}}
{{- $root := .root -}}
{{- $workload := .workload -}}
{{- $name := printf "%s-%s" (include "uniffy.fullname" $root) .component -}}
{{- $scope := dict "root" $root "component" .component "workload" $workload -}}
{{- $stores := list -}}
{{- $own := dict -}}
{{- if .process -}}
{{- $row := index (include "uniffy.access" $root | fromYaml).processes .process -}}
{{- $stores = $row.stores -}}
{{- $_ := set $own "checksum/config" (include "uniffy.configChecksum" $root) -}}
{{- $secrets := list -}}
{{- range list "postgres" "valkey" "storage" "search" }}{{ if has . $row.stores }}{{ $secrets = append $secrets . }}{{ end }}{{ end -}}
{{- if hasKey $row.secrets "calls" }}{{ $secrets = append $secrets "livekit" }}{{ end -}}
{{- $own = merge $own (include "uniffy.secretChecksums" (dict "root" $root "secrets" $secrets) | fromYaml) -}}
{{- end -}}
{{- $ca := dict "root" $root "postgres" (has "postgres" $stores) "storage" (has "storage" $stores) -}}
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ $name }}
  labels: {{- include "uniffy.labels" $scope | nindent 4 }}
spec:
  {{- if not (kindIs "invalid" $workload.replicas) }}
  replicas: {{ $workload.replicas }}
  {{- end }}
  {{- if .waitForSchema }}
  # A pod that waits for the schema makes no progress until the migration ends.
  progressDeadlineSeconds: {{ add $root.Values.migrate.waitSeconds 300 }}
  {{- end }}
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
      # Service variables of the cluster would overwrite settings such as UNIFFY_VALKEY_PORT.
      enableServiceLinks: false
      terminationGracePeriodSeconds: {{ default .grace $workload.terminationGracePeriodSeconds }}
      securityContext: {{- include "uniffy.podSecurity" (dict "uid" .uid "gid" .uid) | nindent 8 }}
      {{- with include "uniffy.scheduling" $scope | trim }}
      {{- . | nindent 6 }}
      {{- end }}
      topologySpreadConstraints: {{- include "uniffy.topologySpread" $scope | nindent 8 }}
      {{- if .waitForSchema }}
      {{- $env := dict }}
      {{- $row := index (include "uniffy.access" $root | fromYaml).processes .process }}
      {{- include "uniffy.env.postgres" (dict "root" $root "env" $env "suffix" $row.suffix) }}
      initContainers:
        - name: wait-for-schema
          image: {{ include "uniffy.appImage" (dict "root" $root "image" .image) }}
          imagePullPolicy: {{ $root.Values.image.pullPolicy }}
          args: [python, -m, uniffy, check-schema, --wait, {{ $root.Values.migrate.waitSeconds | quote }}]
          securityContext: {{- include "uniffy.containerSecurity" . | nindent 12 }}
          resources:
            requests: { cpu: 50m, memory: 128Mi }
            limits: { memory: 512Mi }
          env: {{- include "uniffy.env.render" $env | trim | nindent 12 }}
          volumeMounts:
            - name: tmp
              mountPath: /tmp
            {{- with include "uniffy.ca.mounts" (dict "root" $root "postgres" true) | trim }}
            {{- . | nindent 12 }}
            {{- end }}
      {{- end }}
      containers:
        - name: {{ .component }}
          image: {{ include "uniffy.appImage" (dict "root" $root "image" .image) }}
          imagePullPolicy: {{ $root.Values.image.pullPolicy }}
          {{- with .command }}
          args: {{- toYaml . | nindent 12 }}
          {{- end }}
          securityContext: {{- include "uniffy.containerSecurity" . | nindent 12 }}
          resources: {{- toYaml $workload.resources | nindent 12 }}
          ports:
            - name: {{ .portName }}
              containerPort: {{ .port }}
          startupProbe:
            httpGet: { path: {{ .probe }}, port: {{ .portName }} }
            periodSeconds: 5
            timeoutSeconds: 5
            failureThreshold: 36
          readinessProbe:
            httpGet: { path: {{ .probe }}, port: {{ .portName }} }
            periodSeconds: 10
            timeoutSeconds: 5
            failureThreshold: 3
          livenessProbe:
            httpGet: { path: {{ .probe }}, port: {{ .portName }} }
            periodSeconds: 30
            timeoutSeconds: 5
            failureThreshold: 3
          {{- if .drainEndpoints }}
          # The gateway needs a moment to stop sending requests to this pod.
          lifecycle:
            preStop:
              sleep: { seconds: 5 }
          {{- end }}
          {{- if .process }}
          {{- $env := dict }}
          {{- include "uniffy.env.process" (dict "root" $root "env" $env "process" .process "workload" $workload) }}
          {{- include "uniffy.env.plain" (dict "env" $env "values" (default dict .env)) }}
          envFrom:
            - configMapRef:
                name: {{ include "uniffy.fullname" $root }}-config
          env: {{- include "uniffy.env.render" $env | trim | nindent 12 }}
          {{- end }}
          volumeMounts:
            - name: tmp
              mountPath: /tmp
            {{- if .scratchSizeGiB }}
            - name: scratch
              mountPath: /var/lib/uniffy/media
            {{- end }}
            {{- with include "uniffy.ca.mounts" $ca | trim }}
            {{- . | nindent 12 }}
            {{- end }}
      volumes:
        - name: tmp
          emptyDir:
            sizeLimit: {{ .tmpSize }}
        {{- if .scratchSizeGiB }}
        - name: scratch
          emptyDir:
            sizeLimit: {{ .scratchSizeGiB }}Gi
        {{- end }}
        {{- with include "uniffy.ca.volumes" $ca | trim }}
        {{- . | nindent 8 }}
        {{- end }}
{{- end }}
