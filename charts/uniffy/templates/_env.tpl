{{- define "uniffy.access" -}}
{{- .Files.Get "files/process-access.yaml" -}}
{{- end }}

{{/* Features that decide which optional secrets a process needs. */}}
{{- define "uniffy.features" -}}
{{- $config := .Values.config -}}
always: true
bootstrap: true
calls: {{ .Values.calls.enabled }}
turn: {{ and .Values.calls.enabled (gt (len .Values.calls.turn.urls) 0) }}
mail: {{ ne (default "" $config.UNIFFY_SMTP_USERNAME) "" }}
billing: {{ eq (default "" $config.UNIFFY_BILLING_PROVIDER) "stripe" }}
googleCalendar: {{ ne (default "" $config.UNIFFY_GOOGLE_CALENDAR_CLIENT_ID) "" }}
microsoftCalendar: {{ ne (default "" $config.UNIFFY_MICROSOFT_CALENDAR_CLIENT_ID) "" }}
{{- end }}

{{/*
The helpers below fill the map in .env, name to value or valueFrom. A map keeps
every name unique, which server side apply requires.
*/}}
{{- define "uniffy.env.secret" -}}
{{- $ref := dict "name" (default .root.Values.existingSecret .secret) "key" (default .name .key) -}}
{{- if .optional }}{{ $_ := set $ref "optional" true }}{{ end -}}
{{- $_ := set .env .name (dict "valueFrom" (dict "secretKeyRef" $ref)) -}}
{{- end }}

{{- define "uniffy.env.plain" -}}
{{- $env := .env -}}
{{- range $name, $value := .values -}}
{{- $_ := set $env $name (dict "value" (toString $value)) -}}
{{- end -}}
{{- end }}

{{/* Key of a store credential: with the suffix of the process, or shared by all. */}}
{{- define "uniffy.env.credential" -}}
{{- $key := .name -}}
{{- if eq .credentials "separate" }}{{ $key = printf "%s_%s" .name .suffix }}{{ end -}}
{{- include "uniffy.env.secret" (dict "root" .root "env" .env "name" .name "key" $key "secret" .secret) -}}
{{- end }}

{{/* The PostgreSQL that every process uses: the pod of this chart or your own server. */}}
{{- define "uniffy.postgres.server" -}}
{{- if .Values.postgres.enabled -}}
host: {{ include "uniffy.fullname" . }}-postgres
port: 5432
database: uniffy
credentials: separate
username: ""
tls: { mode: disable, caSecret: { name: "", key: "" } }
{{- else -}}
{{- toYaml .Values.postgres.external -}}
{{- end -}}
{{- end }}

{{/* Major version first, as in the official image. PostgreSQL never starts on the files of another one. */}}
{{- define "uniffy.postgres.directory" -}}
/var/lib/postgresql/18/docker
{{- end }}

{{- define "uniffy.env.postgresServer" -}}
{{- $pg := include "uniffy.postgres.server" .root | fromYaml -}}
{{- $values := dict "UNIFFY_POSTGRES_HOST" $pg.host "UNIFFY_POSTGRES_PORT" $pg.port "UNIFFY_POSTGRES_DATABASE" $pg.database "PGSSLMODE" $pg.tls.mode -}}
{{- if hasPrefix "verify-" $pg.tls.mode -}}
{{- $_ := set $values "PGSSLROOTCERT" (ternary "/etc/uniffy/ca/postgres/ca.crt" "/etc/ssl/certs/ca-certificates.crt" (ne $pg.tls.caSecret.name "")) -}}
{{- end -}}
{{- include "uniffy.env.plain" (dict "env" .env "values" $values) -}}
{{- end }}

{{- define "uniffy.env.postgres" -}}
{{- $pg := include "uniffy.postgres.server" .root | fromYaml -}}
{{- include "uniffy.env.postgresServer" . -}}
{{- $user := ternary (printf "uniffy_%s" (lower .suffix)) $pg.username (eq $pg.credentials "separate") -}}
{{- include "uniffy.env.plain" (dict "env" .env "values" (dict "UNIFFY_POSTGRES_USER" $user)) -}}
{{- include "uniffy.env.credential" (dict "root" .root "env" .env "suffix" .suffix "credentials" $pg.credentials "name" "UNIFFY_POSTGRES_PASSWORD" "secret" (include "uniffy.postgres.secret" .root)) -}}
{{- end }}

{{- define "uniffy.env.postgresOwner" -}}
{{- $pg := include "uniffy.postgres.server" .root | fromYaml -}}
{{- $separate := eq $pg.credentials "separate" -}}
{{- include "uniffy.env.postgresServer" . -}}
{{- include "uniffy.env.plain" (dict "env" .env "values" (dict "UNIFFY_POSTGRES_MIGRATION_USER" (ternary "uniffy_owner" $pg.username $separate))) -}}
{{- include "uniffy.env.secret" (dict "root" .root "env" .env "name" "UNIFFY_POSTGRES_MIGRATION_PASSWORD" "key" (ternary "UNIFFY_POSTGRES_MIGRATION_PASSWORD" "UNIFFY_POSTGRES_PASSWORD" $separate) "secret" (include "uniffy.postgres.secret" .root)) -}}
{{- end }}

{{- define "uniffy.env.valkey" -}}
{{- $valkey := .root.Values.valkey -}}
{{- $external := $valkey.external -}}
{{- $credentials := ternary "separate" $external.credentials $valkey.enabled -}}
{{- $values := dict "UNIFFY_VALKEY_HOST" (printf "%s-valkey" (include "uniffy.fullname" .root)) "UNIFFY_VALKEY_PORT" 6379 "UNIFFY_VALKEY_DATABASE" 0 -}}
{{- if not $valkey.enabled -}}
{{- $values = dict "UNIFFY_VALKEY_HOST" $external.host "UNIFFY_VALKEY_PORT" $external.port "UNIFFY_VALKEY_DATABASE" $external.database -}}
{{- end -}}
{{- if eq $credentials "separate" -}}
{{- $_ := set $values "UNIFFY_VALKEY_USERNAME" (printf "uniffy-%s" (lower .suffix)) -}}
{{- else if $external.username -}}
{{- $_ := set $values "UNIFFY_VALKEY_USERNAME" $external.username -}}
{{- end -}}
{{- include "uniffy.env.plain" (dict "env" .env "values" $values) -}}
{{- include "uniffy.env.credential" (dict "root" .root "env" .env "suffix" .suffix "credentials" $credentials "name" "UNIFFY_VALKEY_PASSWORD" "secret" (include "uniffy.valkey.secret" .root)) -}}
{{- end }}

{{/* The object storage that every process uses: the pod of this chart or your own. */}}
{{- define "uniffy.storage.server" -}}
{{- if .Values.storage.enabled -}}
endpoint: http://{{ include "uniffy.fullname" . }}-storage:9000
region: us-east-1
bucket: uniffy-files
credentials: separate
tls: { caSecret: { name: "", key: "" } }
{{- else -}}
{{- toYaml .Values.storage.external -}}
{{- end -}}
{{- end }}

{{/* The Meilisearch that every process uses: the pod of this chart or your own. */}}
{{- define "uniffy.search.server" -}}
{{- if .Values.search.enabled -}}
url: http://{{ include "uniffy.fullname" . }}-search:7700
indexName: uniffy
{{- else -}}
{{- toYaml .Values.search.external -}}
{{- end -}}
{{- end }}

{{- define "uniffy.env.storage" -}}
{{- $s3 := include "uniffy.storage.server" .root | fromYaml -}}
{{- $values := dict "UNIFFY_S3_ENDPOINT_URL" $s3.endpoint "UNIFFY_S3_REGION" $s3.region "UNIFFY_S3_BUCKET_NAME" $s3.bucket "UNIFFY_S3_USE_SSL" (hasPrefix "https://" $s3.endpoint) -}}
{{- if $s3.tls.caSecret.name }}{{ $_ := set $values "AWS_CA_BUNDLE" "/etc/uniffy/ca/storage/ca.crt" }}{{ end -}}
{{- include "uniffy.env.plain" (dict "env" .env "values" $values) -}}
{{- include "uniffy.env.credential" (dict "root" .root "env" .env "suffix" .suffix "credentials" $s3.credentials "name" "UNIFFY_S3_SECRET_KEY" "secret" (include "uniffy.storage.secret" .root)) -}}
{{- if .root.Values.storage.enabled -}}
{{- include "uniffy.env.plain" (dict "env" .env "values" (dict "UNIFFY_S3_ACCESS_KEY" (printf "uniffy-%s" (lower .suffix)))) -}}
{{- else -}}
{{- include "uniffy.env.credential" (dict "root" .root "env" .env "suffix" .suffix "credentials" $s3.credentials "name" "UNIFFY_S3_ACCESS_KEY") -}}
{{- end -}}
{{- end }}

{{- define "uniffy.env.searchServer" -}}
{{- $search := include "uniffy.search.server" .root | fromYaml -}}
{{- include "uniffy.env.plain" (dict "env" .env "values" (dict "UNIFFY_MEILISEARCH_URL" $search.url "UNIFFY_MEILISEARCH_INDEX_NAME" $search.indexName)) -}}
{{- end }}

{{- define "uniffy.env.search" -}}
{{- include "uniffy.env.searchServer" . -}}
{{- include "uniffy.env.secret" (dict "root" .root "env" .env "name" "UNIFFY_MEILISEARCH_API_KEY" "secret" (include "uniffy.search.secret" .root)) -}}
{{- end }}

{{- define "uniffy.env.searchAdmin" -}}
{{- include "uniffy.env.searchServer" . -}}
{{- include "uniffy.env.secret" (dict "root" .root "env" .env "name" "UNIFFY_MEILISEARCH_MASTER_KEY" "secret" (include "uniffy.search.secret" .root)) -}}
{{- end }}

{{/* Everything one process gets: .process is a row of process-access.yaml. */}}
{{- define "uniffy.env.process" -}}
{{- $root := .root -}}
{{- $env := .env -}}
{{- $process := .process -}}
{{- $row := index (include "uniffy.access" $root | fromYaml).processes $process -}}
{{- $features := include "uniffy.features" $root | fromYaml -}}
{{- range $row.stores -}}
{{- include (printf "uniffy.env.%s" .) (dict "root" $root "env" $env "suffix" $row.suffix) -}}
{{- end -}}
{{- range $feature, $names := $row.secrets -}}
{{- if index $features $feature -}}
{{- range $names -}}
{{- $secret := ternary (include "uniffy.livekit.secret" $root) "" (eq . "UNIFFY_LIVEKIT_API_SECRET") -}}
{{- include "uniffy.env.secret" (dict "root" $root "env" $env "name" . "secret" $secret "optional" (eq $feature "bootstrap")) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $url := include "uniffy.publicUrl" $root -}}
{{- include "uniffy.env.plain" (dict "env" $env "values" (dict "UNIFFY_ENVIRONMENT" "production" "UNIFFY_LOG_FORMAT" "json" "UNIFFY_BASE_URL" $url)) -}}
{{- if and $root.Values.calls.enabled (has "UNIFFY_LIVEKIT_API_SECRET" (default list (index $row.secrets "calls"))) -}}
{{- include "uniffy.env.plain" (dict "env" $env "values" (dict "UNIFFY_LIVEKIT_URL" (include "uniffy.livekit.url" $root) "UNIFFY_LIVEKIT_API_KEY" (include "uniffy.livekit.apiKey" $root) "UNIFFY_LIVEKIT_PUBLIC_URL" $root.Values.calls.publicUrl)) -}}
{{- end -}}
{{- if and $root.Values.calls.enabled $root.Values.calls.turn.urls (has "UNIFFY_TURN_SHARED_SECRET" (default list (index $row.secrets "turn"))) -}}
{{- include "uniffy.env.plain" (dict "env" $env "values" (dict "UNIFFY_TURN_URLS" (join "," $root.Values.calls.turn.urls))) -}}
{{- end -}}
{{- with include "uniffy.livekit.turnUrls" $root -}}
{{- if hasKey $row.secrets "turn" -}}
{{- include "uniffy.env.plain" (dict "env" $env "values" (dict "UNIFFY_LIVEKIT_TURN_URLS" .)) -}}
{{- end -}}
{{- end -}}
{{- include "uniffy.env.plain" (dict "env" $env "values" .workload.env) -}}
{{- range $source := $root.Values.configSecrets -}}
{{- if has $process $source.processes -}}
{{- range $source.keys -}}
{{- include "uniffy.env.secret" (dict "root" $root "env" $env "name" . "secret" $source.name) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end }}

{{- define "uniffy.env.render" -}}
{{- range $name, $source := . }}
- name: {{ $name }}
  {{- if hasKey $source "value" }}
  value: {{ $source.value | quote }}
  {{- else }}
  {{- toYaml $source | nindent 2 }}
  {{- end }}
{{- end }}
{{- end }}

{{/* CA certificates of the stores this process uses. */}}
{{- define "uniffy.ca.mounts" -}}
{{- if and .postgres (include "uniffy.postgres.server" .root | fromYaml).tls.caSecret.name }}
- name: postgres-ca
  mountPath: /etc/uniffy/ca/postgres
  readOnly: true
{{- end }}
{{- if and .storage (include "uniffy.storage.server" .root | fromYaml).tls.caSecret.name }}
- name: storage-ca
  mountPath: /etc/uniffy/ca/storage
  readOnly: true
{{- end }}
{{- end }}

{{- define "uniffy.ca.volumes" -}}
{{- $postgresCa := (include "uniffy.postgres.server" .root | fromYaml).tls.caSecret }}
{{- if and .postgres $postgresCa.name }}
- name: postgres-ca
  secret:
    secretName: {{ $postgresCa.name }}
    items:
      - key: {{ $postgresCa.key }}
        path: ca.crt
{{- end }}
{{- $storageCa := (include "uniffy.storage.server" .root | fromYaml).tls.caSecret }}
{{- if and .storage $storageCa.name }}
- name: storage-ca
  secret:
    secretName: {{ $storageCa.name }}
    items:
      - key: {{ $storageCa.key }}
        path: ca.crt
{{- end }}
{{- end }}
